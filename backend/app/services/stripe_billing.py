"""Stripe: Checkout, the Customer Portal and the webhook that keeps Premium in
step (T-204).

No card details ever reach InterVox: Stripe's own pages take them. Everything
read from Stripe is turned into plain dicts first. Handlers here change the
database session but never commit: the route commits once, so a webhook that
fails half-way changes nothing and Stripe sends it again.
"""

import time
from datetime import datetime, timedelta, timezone

import stripe
from flask import current_app
from sqlalchemy import select

from ..extensions import db
from ..models import BillingAccount, StripeEvent, User
from ..models.base import utcnow
from . import billing

PLANS = ("monthly", "pass", "yearly")
PRICE_KEYS = {
    "monthly": "STRIPE_PRICE_MONTHLY",
    "pass": "STRIPE_PRICE_3MONTH",
    "yearly": "STRIPE_PRICE_YEARLY",
}
PLAN_NAMES = {
    "monthly": "Premium Monthly",
    "pass": "3-Month Pass",
    "yearly": "Premium Yearly",
}
PRICES_TTL_S = 3600
# Stripe wants a trial to end at least 48 hours ahead; a pass ending sooner
# than this just lets the new plan start now.
MIN_TRIAL = timedelta(hours=49)
ENDED = ("canceled", "incomplete_expired")

_prices: dict = {"at": 0.0, "plans": None}


class BillingError(Exception):
    """Something the user can act on: shown as the error message."""

    def __init__(self, message: str, status: int = 400):
        self.message = message
        self.status = status
        super().__init__(message)


UNAVAILABLE = "Payments aren't available right now. Try again in a minute."


def client() -> stripe.StripeClient:
    return stripe.StripeClient(
        current_app.config["STRIPE_SECRET_KEY"], max_network_retries=1
    )


def _plain(obj) -> dict:
    return obj.to_dict() if hasattr(obj, "to_dict") else dict(obj or {})


def _when(ts: int | None) -> datetime | None:
    if not ts:
        return None
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).replace(tzinfo=None)


def price_id(plan: str) -> str:
    return current_app.config[PRICE_KEYS[plan]]


def plan_of_price(pid: str | None) -> str | None:
    return next((p for p in PLANS if pid and price_id(p) == pid), None)


# --- prices ------------------------------------------------------------------------


def _saving(price: int, instead: int) -> int:
    """Whole percent saved against paying month by month (never rounded up)."""
    return max(0, int((instead - price) * 100 // instead)) if instead else 0


def plans() -> list[dict]:
    """The three prices as Stripe has them (cached an hour), with the savings
    worked out from the real amounts, so a price changed in Stripe shows here."""
    if _prices["plans"] is not None and time.monotonic() - _prices["at"] < PRICES_TTL_S:
        return _prices["plans"]
    try:
        raw = {p: _plain(client().v1.prices.retrieve(price_id(p))) for p in PLANS}
    except stripe.StripeError as err:
        current_app.logger.warning("Stripe prices: %s", type(err).__name__)
        raise BillingError(UNAVAILABLE, 502) from err
    monthly = raw["monthly"]["unit_amount"]
    out = []
    for plan in PLANS:
        price = raw[plan]
        amount = price["unit_amount"]
        recurring = price.get("recurring") or {}
        saves = (
            _saving(amount, monthly * 12)
            if plan == "yearly"
            else _saving(amount, monthly * 3) if plan == "pass" else 0
        )
        out.append(
            {
                "plan": plan,
                "name": PLAN_NAMES[plan],
                "amount": amount,
                "currency": price.get("currency", "usd"),
                "interval": recurring.get("interval"),
                "one_time": plan == "pass",
                "days": current_app.config["PASS_DAYS"] if plan == "pass" else None,
                "save_percent": saves,
            }
        )
    _prices.update(at=time.monotonic(), plans=out)
    return out


def clear_price_cache() -> None:
    _prices.update(at=0.0, plans=None)


# --- checkout and portal -----------------------------------------------------------


def _account(user_id: int) -> BillingAccount:
    acct = billing.account(user_id)
    if acct is None:
        acct = BillingAccount(user_id=user_id, cancel_at_period_end=False)
        db.session.add(acct)
        db.session.flush()
    return acct


def ensure_customer(user: User) -> BillingAccount:
    acct = _account(user.id)
    if not acct.stripe_customer_id:
        customer = client().v1.customers.create(
            params={
                "email": user.email,
                "name": user.name or None,
                "metadata": {"user_id": str(user.id)},
            }
        )
        acct.stripe_customer_id = _plain(customer)["id"]
        db.session.commit()
    return acct


def _has_subscription(acct: BillingAccount | None) -> bool:
    return bool(
        acct and acct.stripe_subscription_id and billing.subscription_active(acct)
    )


def _day(when: datetime) -> str:
    return f"{when:%B} {when.day}, {when.year}"


def checkout(user: User, plan: str, origin: str) -> str:
    """A Stripe Checkout URL for this plan."""
    if plan not in PLANS:
        raise BillingError("Choose Monthly, the 3-Month Pass or Yearly")
    acct = billing.account(user.id)
    if _has_subscription(acct):
        name = PLAN_NAMES[acct.plan]
        if plan != "pass":
            # Switching Monthly <-> Yearly or renewing happens in the portal.
            raise BillingError(
                f"You already have {name}. Use Manage billing on your Account "
                "page to switch between Monthly and Yearly, or to renew it.",
                409,
            )
        if not acct.cancel_at_period_end:
            raise BillingError(
                f"{name} renews on {_day(acct.premium_until)}. To switch to the "
                "3-Month Pass, cancel it in Manage billing first: the pass then "
                "starts when it ends.",
                409,
            )
        # A cancelled plan still running: the pass waits for it (grant_pass).
    try:
        acct = ensure_customer(user)
        params: dict = {
            "mode": "payment" if plan == "pass" else "subscription",
            "customer": acct.stripe_customer_id,
            "client_reference_id": str(user.id),
            "line_items": [{"price": price_id(plan), "quantity": 1}],
            "allow_promotion_codes": True,
            # Cards only. Newer API versions refuse `payment_method_types` (T-206).
            "allowed_payment_method_types": ["card"],
            # Adaptive Pricing: people abroad see and pay in their own currency;
            # the session, prices and our records stay in USD (T-204).
            "adaptive_pricing": {"enabled": True},
            "metadata": {"user_id": str(user.id), "plan": plan},
            "success_url": f"{origin}/billing/success?session_id={{CHECKOUT_SESSION_ID}}",
            "cancel_url": f"{origin}/pricing",
        }
        if plan != "pass":
            sub: dict = {"metadata": {"user_id": str(user.id), "plan": plan}}
            # A pass still running: the plan starts billing when it ends.
            if billing.pass_active(acct) and acct.pass_until - utcnow() > MIN_TRIAL:
                sub["trial_end"] = int(
                    acct.pass_until.replace(tzinfo=timezone.utc).timestamp()
                )
            params["subscription_data"] = sub
        session = _plain(client().v1.checkout.sessions.create(params=params))
    except stripe.StripeError as err:
        current_app.logger.warning("Stripe checkout: %s", type(err).__name__)
        raise BillingError(UNAVAILABLE, 502) from err
    return session["url"]


def portal(user: User, origin: str) -> str:
    acct = billing.account(user.id)
    if acct is None or not acct.stripe_customer_id:
        raise BillingError("There's no billing to manage yet", 404)
    try:
        session = client().v1.billing_portal.sessions.create(
            params={
                "customer": acct.stripe_customer_id,
                "return_url": f"{origin}/account",
            }
        )
    except stripe.StripeError as err:
        current_app.logger.warning("Stripe portal: %s", type(err).__name__)
        raise BillingError(UNAVAILABLE, 502) from err
    return _plain(session)["url"]


def sync_checkout(user: User, session_id: str) -> None:
    """The success page's check, so Premium shows even if the webhook is late."""
    try:
        session = _plain(client().v1.checkout.sessions.retrieve(session_id))
    except stripe.StripeError as err:
        raise BillingError("That checkout wasn't found", 404) from err
    if str(session.get("client_reference_id")) != str(user.id):
        raise BillingError("That checkout wasn't found", 404)
    apply_checkout(session)


# --- applying what Stripe says -----------------------------------------------------


def _user_id(obj: dict) -> int | None:
    ref = obj.get("client_reference_id") or (obj.get("metadata") or {}).get("user_id")
    try:
        return int(ref) if ref else None
    except ValueError:
        return None


def _seen(key: str, kind: str) -> bool:
    """Mark a one-off grant as done; True if it was done before."""
    if db.session.get(StripeEvent, key) is not None:
        return True
    db.session.add(StripeEvent(id=key, type=kind))
    db.session.flush()
    return False


def apply_checkout(session: dict) -> None:
    user_id = _user_id(session)
    if user_id is None or db.session.get(User, user_id) is None:
        return  # an account deleted since: nothing to give
    acct = _account(user_id)
    if session.get("customer") and not acct.stripe_customer_id:
        acct.stripe_customer_id = session["customer"]
    if session.get("mode") == "payment":
        if session.get("payment_status") != "paid":
            return
        if _seen(f"pass:{session['id']}", "pass_granted"):
            return  # the webhook and the success page both report it
        grant_pass(acct)
    elif session.get("mode") == "subscription" and session.get("subscription"):
        sub = session["subscription"]
        sub_id = sub["id"] if isinstance(sub, dict) else sub
        sync_subscription(retrieve_subscription(sub_id))


def grant_pass(acct: BillingAccount) -> None:
    """A 3-Month Pass: PASS_DAYS from whatever Premium already runs (a pass, or
    a cancelled subscription's last paid day), else from now. Only pass_until
    changes, so the subscription's own events can't shorten it (T-209)."""
    now = utcnow()
    start = now
    if billing.pass_active(acct, now):
        start = max(start, acct.pass_until)
    if billing.subscription_active(acct, now):
        start = max(start, acct.premium_until)
    acct.pass_until = start + timedelta(days=current_app.config["PASS_DAYS"])


def apply_refund(charge: dict) -> None:
    """A 3-Month Pass refunded in full (by the owner, in Stripe's dashboard:
    the website has no refund button) takes back that pass's PASS_DAYS, so
    Premium ends if it has no days left (T-213). A partial refund changes
    nothing. A refunded subscription payment changes nothing here either:
    cancelling the subscription in Stripe ends that Premium through its own
    events."""
    if not charge.get("refunded"):
        return
    pi = charge.get("payment_intent")
    pi_id = pi["id"] if isinstance(pi, dict) else pi
    if not pi_id:
        return
    found = (
        _plain(
            client().v1.checkout.sessions.list(
                params={"payment_intent": pi_id, "limit": 1}
            )
        ).get("data")
        or []
    )
    session = _plain(found[0]) if found else {}
    if session.get("mode") != "payment":
        return  # not a pass bought through Checkout
    if db.session.get(StripeEvent, f"pass:{session['id']}") is None:
        return  # never granted, so nothing to take back
    if _seen(f"refund:{session['id']}", "pass_refunded"):
        return  # Stripe can report the same refund more than once
    user_id = _user_id(session)
    acct = billing.account(user_id) if user_id is not None else None
    if acct is None or acct.pass_until is None:
        return
    now = utcnow()
    left = acct.pass_until - timedelta(days=current_app.config["PASS_DAYS"])
    acct.pass_until = left if left > now else now


def retrieve_subscription(sub_id: str) -> dict:
    return _plain(client().v1.subscriptions.retrieve(sub_id))


def _period_end(sub: dict) -> datetime | None:
    # Newer Stripe API versions keep the period on each subscription item.
    items = (sub.get("items") or {}).get("data") or []
    ends = [i.get("current_period_end") for i in items if i.get("current_period_end")]
    return _when(sub.get("current_period_end") or (max(ends) if ends else None))


def sync_subscription(sub: dict) -> None:
    """Set Premium from the subscription as Stripe has it now (re-read, so
    events arriving out of order can't leave the wrong state)."""
    acct = db.session.scalar(
        select(BillingAccount).filter_by(stripe_subscription_id=sub["id"])
    )
    if acct is None and sub.get("customer"):
        acct = db.session.scalar(
            select(BillingAccount).filter_by(stripe_customer_id=sub["customer"])
        )
    if acct is None:
        user_id = _user_id(sub)
        if user_id is None or db.session.get(User, user_id) is None:
            return
        acct = _account(user_id)
    if acct.stripe_subscription_id and acct.stripe_subscription_id != sub["id"]:
        if sub.get("status") in ENDED or _has_subscription(acct):
            return  # an older subscription: the current one decides
    items = (sub.get("items") or {}).get("data") or []
    pid = (items[0].get("price") or {}).get("id") if items else None
    acct.plan = (
        plan_of_price(pid) or (sub.get("metadata") or {}).get("plan") or "monthly"
    )
    acct.stripe_subscription_id = sub["id"]
    if sub.get("customer") and not acct.stripe_customer_id:
        acct.stripe_customer_id = sub["customer"]
    acct.status = sub.get("status")
    acct.premium_until = _period_end(sub)
    acct.cancel_at_period_end = bool(
        sub.get("cancel_at_period_end") or sub.get("cancel_at")
    )


def _invoice_subscription(invoice: dict) -> str | None:
    sub = invoice.get("subscription")
    if not sub:
        parent = invoice.get("parent") or {}
        sub = (parent.get("subscription_details") or {}).get("subscription")
    return sub["id"] if isinstance(sub, dict) else sub


SUBSCRIPTION_EVENTS = (
    "customer.subscription.created",
    "customer.subscription.updated",
    "customer.subscription.deleted",
)
CHECKOUT_EVENTS = (
    "checkout.session.completed",
    "checkout.session.async_payment_succeeded",
)
INVOICE_EVENTS = ("invoice.paid", "invoice.payment_failed")
REFUND_EVENTS = ("charge.refunded",)


def handle_event(event: dict) -> None:
    kind = event.get("type")
    obj = (event.get("data") or {}).get("object") or {}
    if kind in CHECKOUT_EVENTS:
        apply_checkout(obj)
    elif kind in SUBSCRIPTION_EVENTS:
        sync_subscription(retrieve_subscription(obj["id"]))
    elif kind in REFUND_EVENTS:
        apply_refund(obj)
    elif kind in INVOICE_EVENTS:
        sub_id = _invoice_subscription(obj)
        if sub_id:
            sync_subscription(retrieve_subscription(sub_id))


def verify(payload: bytes, signature: str | None) -> dict:
    """The event, if Stripe signed it; BillingError(400) otherwise."""
    import json

    secret = current_app.config["STRIPE_WEBHOOK_SECRET"]
    if not secret:
        raise BillingError("Webhooks aren't set up", 404)
    try:
        stripe.WebhookSignature.verify_header(payload, signature, secret, 300)
    except stripe.SignatureVerificationError as err:
        raise BillingError("Bad signature", 400) from err
    try:
        return json.loads(payload)
    except ValueError as err:
        raise BillingError("Bad payload", 400) from err


# --- deleting an account -----------------------------------------------------------


def forget_customer(user_id: int) -> None:
    """Before an account is deleted: delete its Stripe customer, which also
    cancels any subscription at once, so a deleted account is never charged.
    Raises BillingError if Stripe can't be reached (the account is kept)."""
    acct = billing.account(user_id)
    if acct is None or not acct.stripe_customer_id:
        return
    if not current_app.config.get("STRIPE_SECRET_KEY"):
        if acct.stripe_subscription_id and acct.status not in ENDED:
            raise BillingError(
                "Your subscription can't be cancelled right now, so your account "
                "wasn't deleted. Try again later.",
                503,
            )
        return
    try:
        client().v1.customers.delete(acct.stripe_customer_id)
    except stripe.InvalidRequestError as err:
        if getattr(err, "code", None) != "resource_missing":
            raise BillingError(UNAVAILABLE, 503) from err
    except stripe.StripeError as err:
        raise BillingError(
            "Your subscription couldn't be cancelled just now, so your account "
            "wasn't deleted. Try again in a minute.",
            503,
        ) from err
