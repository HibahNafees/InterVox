"""Premium and the free allowances (T-204).

PAYMENTS decides who the paywall applies to:
  off   nobody (the default: the app works exactly as before)
  test  only accounts in PAYMENTS_TEST_EMAILS (Stripe test keys)
  on    every account
Admins (ADMIN_EMAILS) and demo accounts never pay and never see a paywall.

Everyone else gets FREE[feature] lifetime uses per feature, then needs Premium.
Uses count from when allowances started: usage before T-204 shipped never counts,
so existing accounts start with their full allowance. A use is reserved with one conditional UPDATE before
any Fire call, so two tabs can't both take the last one; a failed call gives it back.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta

from flask import current_app
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import BillingAccount, FreeUse, User
from ..models.base import utcnow

MODES = ("off", "test", "on")

# Every allowance, in one place: feature -> (lifetime free uses, max minutes or None).
FREE: dict[str, tuple[int, int | None]] = {
    "interview": (1, 30),
    "reverse": (1, 15),
    "pressure": (1, 15),
    "panel": (1, 15),
    "negotiation": (1, 15),
    "debrief": (1, None),
    "decoder": (3, None),
    "retry": (3, None),
    "coding": (1, None),
    "system_design": (1, None),
    "gap_analysis": (1, None),
    "cheat_sheet": (1, None),
    "thank_you": (1, None),
    "company_research": (1, None),
    "questions_to_ask": (1, None),
    "lab": (0, None),
}

# How each feature reads in a message: (one, many).
LABELS: dict[str, tuple[str, str]] = {
    "interview": ("interview", "interviews"),
    "reverse": ("reverse interview", "reverse interviews"),
    "pressure": ("pressure interview", "pressure interviews"),
    "panel": ("panel interview", "panel interviews"),
    "negotiation": ("negotiation practice", "negotiation practices"),
    "debrief": ("debrief", "debriefs"),
    "decoder": ("decode", "decodes"),
    "retry": ("Try again", "Try agains"),
    "coding": ("coding round", "coding rounds"),
    "system_design": ("system design round", "system design rounds"),
    "gap_analysis": ("gap analysis", "gap analyses"),
    "cheat_sheet": ("cheat sheet", "cheat sheets"),
    "thank_you": ("thank-you email", "thank-you emails"),
    "company_research": ("company research", "company research runs"),
    "questions_to_ask": ("questions-to-ask coach", "questions-to-ask coach runs"),
    "lab": ("Chat Lab", "Chat Lab"),
}

SUBSCRIPTION_OK = ("active", "trialing")
PASS_REMINDER_DAYS = 3
UPGRADE_URL = "/pricing"


class PaymentRequired(Exception):
    """The feature's free uses are gone (or it's Premium only): HTTP 402."""

    def __init__(self, feature: str, message: str | None = None):
        self.feature = feature
        self.message = message or used_up_message(feature)
        super().__init__(self.message)


def used_up_message(feature: str) -> str:
    free = FREE[feature][0]
    if free == 0:
        return f"{LABELS[feature][0]} is part of Premium. Upgrade to use it."
    one, many = LABELS[feature]
    used = f"your free {one}" if free == 1 else f"your {free} free {many}"
    return f"You've used {used}. Upgrade to Premium to keep practicing."


def too_long_message(feature: str, max_min: int) -> str:
    many = LABELS[feature][1]
    return (
        f"Free {many} are up to {max_min} minutes. Choose {max_min} minutes or "
        "less, or upgrade to Premium for longer ones."
    )


# --- who pays ------------------------------------------------------------------


def mode() -> str:
    m = current_app.config.get("PAYMENTS", "off")
    # An unknown value fails safe: nothing changes for anyone.
    return m if m in MODES else "off"


def exempt(user: User | None) -> bool:
    """Admins and demo accounts never pay."""
    from .admin import is_admin

    return user is not None and (user.is_demo or is_admin(user))


def applies(user: User | None) -> bool:
    """Whether payments (pricing, Premium, free allowances) apply to this account."""
    m = mode()
    if user is None or m == "off" or exempt(user):
        return False
    if m == "test":
        return user.email.lower() in current_app.config["PAYMENTS_TEST_EMAILS"]
    return True


def account(user_id: int) -> BillingAccount | None:
    return db.session.get(BillingAccount, user_id)


def subscription_active(
    acct: BillingAccount | None, now: datetime | None = None
) -> bool:
    """A paid (or trialing) subscription, renewing or cancelled but not ended."""
    return bool(
        acct is not None
        and acct.plan in ("monthly", "yearly")
        and acct.status in SUBSCRIPTION_OK
        and acct.premium_until is not None
        and acct.premium_until > (now or utcnow())
    )


def pass_active(acct: BillingAccount | None, now: datetime | None = None) -> bool:
    return bool(
        acct is not None
        and acct.pass_until is not None
        and acct.pass_until > (now or utcnow())
    )


def premium_active(acct: BillingAccount | None, now: datetime | None = None) -> bool:
    return subscription_active(acct, now) or pass_active(acct, now)


def is_premium(user: User | None) -> bool:
    return user is not None and premium_active(account(user.id))


def paywalled(user: User | None) -> bool:
    """Free allowances apply: payments are on for them and they aren't Premium."""
    return applies(user) and not is_premium(user)


def budget_exempt(user: User | None) -> bool:
    """The monthly Fire budget limits free users only (never with PAYMENTS=off)."""
    if user is None or mode() == "off":
        return False
    return exempt(user) or (applies(user) and is_premium(user))


# --- reserving free uses ---------------------------------------------------------


def _ensure_row(user_id: int, feature: str) -> None:
    if db.session.get(FreeUse, (user_id, feature)) is not None:
        return
    try:
        with db.session.begin_nested():
            db.session.add(FreeUse(user_id=user_id, feature=feature, used=0))
    except IntegrityError:
        pass  # another request made it first
    db.session.commit()


def used(user_id: int, feature: str) -> int:
    row = db.session.get(FreeUse, (user_id, feature))
    return row.used if row is not None else 0


def check_minutes(user: User | None, feature: str, minutes: int | None) -> None:
    max_min = FREE[feature][1]
    if minutes is not None and max_min is not None and paywalled(user):
        if minutes > max_min:
            raise PaymentRequired(feature, too_long_message(feature, max_min))


def reserve(
    user: User | None,
    feature: str,
    n: int = 1,
    minutes: int | None = None,
    offset: int = 0,
) -> bool:
    """Take n free uses before any Fire call, or raise PaymentRequired.

    True when free uses were taken (give them back with release() if the work
    fails), False when nothing was needed (Premium, exempt, payments off).
    `offset` counts uses made elsewhere (signed-out decodes from the same visitor).
    """
    if n <= 0 or not paywalled(user):
        return False
    check_minutes(user, feature, minutes)
    free = FREE[feature][0]
    if free == 0:
        raise PaymentRequired(feature)
    _ensure_row(user.id, feature)
    taken = db.session.execute(
        db.update(FreeUse)
        .where(
            FreeUse.user_id == user.id,
            FreeUse.feature == feature,
            FreeUse.used + n + offset <= free,
        )
        .values(used=FreeUse.used + n)
        .execution_options(synchronize_session=False)
    ).rowcount
    db.session.commit()
    if not taken:
        raise PaymentRequired(feature)
    return True


def release(user_id: int, feature: str, n: int = 1) -> None:
    """Give back free uses whose work failed before it was done."""
    if n <= 0:
        return
    db.session.execute(
        db.update(FreeUse)
        .where(
            FreeUse.user_id == user_id,
            FreeUse.feature == feature,
            FreeUse.used >= n,
        )
        .values(used=FreeUse.used - n)
        .execution_options(synchronize_session=False)
    )
    db.session.commit()


@contextmanager
def using(
    user_id: int | None,
    feature: str,
    n: int = 1,
    minutes: int | None = None,
    offset: int = 0,
) -> Iterator[bool]:
    """Reserve n free uses for the work in the block; give them back if it fails.

    Yields whether uses were taken (False for Premium, exempt, payments off)."""
    taken = reserve(user_of(user_id), feature, n, minutes, offset)
    try:
        yield taken
    except BaseException:
        if taken:
            db.session.rollback()
            release(user_id, feature, n)
        raise


def require(user: User | None, feature: str, offset: int = 0) -> None:
    """Raise PaymentRequired unless a use is left, without taking one."""
    if not paywalled(user):
        return
    if used(user.id, feature) + offset >= FREE[feature][0]:
        raise PaymentRequired(feature)


def user_of(user_id: int | None) -> User | None:
    return db.session.get(User, user_id) if user_id is not None else None


# --- what the website shows ------------------------------------------------------


def offsets(user: User) -> dict[str, int]:
    """Uses made before signing in that count (signed-out decodes from this visitor)."""
    from flask import has_request_context, request

    from .decoder import ip_hash, visitor_decodes

    if not has_request_context() or not paywalled(user):
        return {}
    return {"decoder": visitor_decodes(ip_hash(request.remote_addr))}


def allowances(user: User, offsets: dict[str, int] | None = None) -> dict:
    offsets = offsets or {}
    out = {}
    for feature, (free, max_min) in FREE.items():
        n = min(free, used(user.id, feature) + offsets.get(feature, 0))
        out[feature] = {
            "free": free,
            "used": n,
            "left": max(0, free - n),
            "max_minutes": max_min,
        }
    return out


def summary(user: User, offsets: dict[str, int] | None = None) -> dict:
    """The billing block for /auth/me and /billing/me (only when applies(user))."""
    acct = account(user.id)
    now = utcnow()
    sub_on = subscription_active(acct, now)
    pass_on = pass_active(acct, now)
    premium = sub_on or pass_on
    # What runs now: the subscription while it lasts, then the pass.
    plan = acct.plan if sub_on else "pass" if pass_on else None
    ends = acct.premium_until if sub_on else acct.pass_until if pass_on else None
    # A pass waiting for a subscription to end (shown as "then your pass runs").
    pass_after = acct.pass_until if sub_on and pass_on else None
    pass_ends_soon = bool(
        plan == "pass" and ends - now <= timedelta(days=PASS_REMINDER_DAYS)
    )
    return {
        "mode": mode(),
        "premium": premium,
        "plan": plan,
        "status": acct.status if acct is not None else None,
        "premium_until": ends.isoformat() + "Z" if ends else None,
        "cancel_at_period_end": bool(sub_on and acct.cancel_at_period_end),
        "pass_until": pass_after.isoformat() + "Z" if pass_after else None,
        "pass_ends_soon": pass_ends_soon,
        "has_customer": bool(acct and acct.stripe_customer_id),
        "allowances": None if premium else allowances(user, offsets),
    }
