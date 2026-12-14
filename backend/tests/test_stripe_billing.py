"""Stripe (T-204): prices, Checkout, the Portal, the success-page sync, the
webhook (signature, duplicates, each event) and cancel-on-delete. Stripe is
always faked; webhook signatures are real HMACs."""

import hashlib
import hmac
import json
import time
from datetime import timedelta

import pytest
import stripe

from app.extensions import db
from app.models import BillingAccount, StripeEvent, User
from app.models.base import utcnow
from app.services import billing, stripe_billing

DAY = 86400


class FakeStripe:
    """Just enough of StripeClient.v1, recording every call."""

    def __init__(self):
        self.calls: list[tuple] = []
        self.subs: dict[str, dict] = {}
        self.sessions: dict[str, dict] = {}
        self.fail = False
        self.amounts = {
            "price_monthly": 1999,
            "price_3month": 4499,
            "price_yearly": 12999,
        }
        fake = self

        class Resource:
            def __init__(self, name):
                self.name = name

            def __getattr__(self, verb):
                def call(*args, **kw):
                    if fake.fail:
                        raise stripe.APIConnectionError("down")
                    fake.calls.append((self.name, verb, args, kw.get("params")))
                    return getattr(fake, f"{self.name}_{verb}")(*args, **kw)

                return call

        class V1:
            prices = Resource("prices")
            customers = Resource("customers")
            subscriptions = Resource("subscriptions")

            class checkout:
                sessions = Resource("checkout")

            class billing_portal:
                sessions = Resource("portal")

        self.v1 = V1()

    def prices_retrieve(self, pid):
        out = {"id": pid, "unit_amount": self.amounts[pid], "currency": "usd"}
        if pid != "price_3month":
            out["recurring"] = {"interval": "year" if "year" in pid else "month"}
        return out

    def customers_create(self, params):
        return {"id": "cus_1"}

    def customers_delete(self, cid):
        for sub in self.subs.values():
            sub["status"] = "canceled"
        return {"id": cid, "deleted": True}

    def checkout_create(self, params):
        return {"id": "cs_new", "url": "https://checkout.stripe.test/cs_new"}

    def checkout_retrieve(self, sid):
        return self.sessions[sid]

    def checkout_list(self, params):
        pi = params.get("payment_intent")
        return {
            "data": [x for x in self.sessions.values() if x.get("payment_intent") == pi]
        }

    def portal_create(self, params):
        return {"url": "https://billing.stripe.test/p"}

    def subscriptions_retrieve(self, sid):
        return self.subs[sid]


@pytest.fixture()
def stripe_fake(app, monkeypatch):
    app.config["PAYMENTS"] = "on"
    fake = FakeStripe()
    monkeypatch.setattr(stripe_billing, "client", lambda: fake)
    stripe_billing.clear_price_cache()
    yield fake
    stripe_billing.clear_price_cache()


def sub(status="active", price="price_monthly", days=30, sid="sub_1", **extra):
    return {
        "id": sid,
        "customer": "cus_1",
        "status": status,
        "metadata": {"user_id": "1"},
        "cancel_at_period_end": False,
        "items": {
            "data": [
                {
                    "price": {"id": price},
                    "current_period_end": int(time.time()) + days * DAY,
                }
            ]
        },
        **extra,
    }


def signed(app, event: dict, secret: str | None = None) -> tuple[bytes, dict]:
    payload = json.dumps(event).encode()
    t = int(time.time())
    key = (secret or app.config["STRIPE_WEBHOOK_SECRET"]).encode()
    sig = hmac.new(key, f"{t}.".encode() + payload, hashlib.sha256).hexdigest()
    return payload, {"Stripe-Signature": f"t={t},v1={sig}"}


def send(client, app, event, secret=None):
    payload, headers = signed(app, event, secret)
    return client.post(
        "/api/billing/webhook",
        data=payload,
        headers={**headers, "Content-Type": "application/json"},
    )


def event(kind, obj, eid=None):
    return {
        "id": eid or f"evt_{kind}_{obj.get('id')}",
        "type": kind,
        "data": {"object": obj},
    }


def acct() -> BillingAccount | None:
    db.session.expire_all()
    return db.session.get(BillingAccount, 1)


def premium() -> bool:
    return billing.is_premium(db.session.get(User, 1))


# --- what's visible --------------------------------------------------------------


def test_payments_off_hides_every_route_but_the_webhook(client, auth):
    for method, url in (
        ("get", "/api/billing/plans"),
        ("get", "/api/billing/me"),
        ("post", "/api/billing/checkout"),
        ("post", "/api/billing/portal"),
        ("post", "/api/billing/sync"),
    ):
        assert getattr(client, method)(url, headers=auth).status_code == 404, url
    assert "billing" not in client.get("/api/auth/me", headers=auth).get_json()["user"]


def test_test_mode_shows_billing_to_testers_only(
    app, client, auth, signup, stripe_fake
):
    app.config["PAYMENTS"] = "test"
    assert client.get("/api/billing/plans").status_code == 404
    assert client.get("/api/billing/me", headers=auth).status_code == 404
    app.config["PAYMENTS_TEST_EMAILS"] = {"ada@example.com"}
    assert client.get("/api/billing/plans", headers=auth).status_code == 200
    me = client.get("/api/auth/me", headers=auth).get_json()["user"]
    assert me["billing"]["premium"] is False
    assert me["billing"]["allowances"]["decoder"]["left"] == 3


def test_admins_never_see_billing(app, client, auth, stripe_fake):
    app.config["ADMIN_EMAILS"] = {"ada@example.com"}
    assert client.get("/api/billing/me", headers=auth).status_code == 404
    assert "billing" not in client.get("/api/auth/me", headers=auth).get_json()["user"]


def test_plans_show_real_amounts_and_savings_cached(client, stripe_fake):
    plans = client.get("/api/billing/plans").get_json()["plans"]
    by = {p["plan"]: p for p in plans}
    assert by["monthly"]["amount"] == 1999 and by["monthly"]["save_percent"] == 0
    assert (
        by["yearly"]["save_percent"] == 45
    )  # 129.99 vs 239.88: 45.8%, never rounded up
    assert by["pass"]["save_percent"] == 24  # 44.99 vs 59.97: 24.98%
    assert by["pass"]["one_time"] and by["pass"]["days"] == 90
    reads = len(stripe_fake.calls)
    client.get("/api/billing/plans")
    assert len(stripe_fake.calls) == reads  # an hour's cache


def test_plans_unavailable(client, stripe_fake):
    stripe_fake.fail = True
    res = client.get("/api/billing/plans")
    assert res.status_code == 502 and "Try again" in res.get_json()["error"]


# --- checkout -------------------------------------------------------------------


def test_checkout_for_each_plan(client, auth, stripe_fake):
    for plan, mode in (
        ("monthly", "subscription"),
        ("yearly", "subscription"),
        ("pass", "payment"),
    ):
        res = client.post(
            "/api/billing/checkout",
            json={"plan": plan},
            headers={**auth, "Origin": "http://localhost:5173"},
        )
        assert res.get_json()["url"].startswith("https://checkout.stripe.test/")
        params = stripe_fake.calls[-1][3]
        assert params["mode"] == mode
        assert params["allow_promotion_codes"] is True
        # Local currency abroad (Adaptive Pricing); cards only, the new way (T-206).
        assert params["adaptive_pricing"] == {"enabled": True}
        assert params["allowed_payment_method_types"] == ["card"]
        assert "payment_method_types" not in params
        assert params["client_reference_id"] == "1"
        assert params["success_url"].startswith("http://localhost:5173/billing/success")
    assert [c[1] for c in stripe_fake.calls].count("create") == 4  # one customer
    assert acct().stripe_customer_id == "cus_1"


def test_checkout_ignores_a_foreign_origin(client, auth, stripe_fake):
    client.post(
        "/api/billing/checkout",
        json={"plan": "monthly"},
        headers={**auth, "Origin": "https://evil.example"},
    )
    assert stripe_fake.calls[-1][3]["cancel_url"] == "http://localhost:5173/pricing"


def test_checkout_refuses_a_second_subscription_and_bad_plans(
    client, auth, stripe_fake
):
    assert (
        client.post(
            "/api/billing/checkout", json={"plan": "gold"}, headers=auth
        ).status_code
        == 400
    )
    stripe_fake.subs["sub_1"] = sub()
    assert (
        send(
            client,
            client.application,
            event("customer.subscription.created", {"id": "sub_1"}),
        ).status_code
        == 200
    )
    res = client.post("/api/billing/checkout", json={"plan": "yearly"}, headers=auth)
    assert res.status_code == 409 and "Manage billing" in res.get_json()["error"]


def test_a_plan_bought_during_a_pass_starts_when_the_pass_ends(
    client, auth, stripe_fake
):
    db.session.add(
        BillingAccount(
            user_id=1,
            stripe_customer_id="cus_1",
            pass_until=utcnow() + timedelta(days=20),
        )
    )
    db.session.commit()
    client.post("/api/billing/checkout", json={"plan": "monthly"}, headers=auth)
    trial_end = stripe_fake.calls[-1][3]["subscription_data"]["trial_end"]
    assert abs(trial_end - (time.time() + 20 * DAY)) < 60


# --- the three plans through to Premium --------------------------------------------


def test_monthly_through_the_webhook_then_cancelled(app, client, auth, stripe_fake):
    stripe_fake.subs["sub_1"] = sub()
    done = event(
        "checkout.session.completed",
        {
            "id": "cs_1",
            "mode": "subscription",
            "subscription": "sub_1",
            "client_reference_id": "1",
            "customer": "cus_1",
        },
    )
    assert send(client, app, done).status_code == 200
    assert premium() and acct().plan == "monthly"
    assert (
        client.get("/api/billing/me", headers=auth).get_json()["billing"]["allowances"]
        is None
    )

    stripe_fake.subs["sub_1"] = sub(cancel_at_period_end=True)
    send(client, app, event("customer.subscription.updated", {"id": "sub_1"}, "evt_u1"))
    assert premium() and acct().cancel_at_period_end

    stripe_fake.subs["sub_1"] = sub(status="canceled")
    send(client, app, event("customer.subscription.deleted", {"id": "sub_1"}))
    assert not premium()  # back to the free allowances; nothing deleted


def test_yearly_renewal_and_failed_payment(app, client, auth, stripe_fake):
    stripe_fake.subs["sub_1"] = sub(price="price_yearly", days=365)
    send(client, app, event("customer.subscription.created", {"id": "sub_1"}))
    assert premium() and acct().plan == "yearly"

    stripe_fake.subs["sub_1"] = sub(status="past_due", price="price_yearly", days=2)
    # Newer API versions put the subscription under invoice.parent.
    failed = {
        "id": "in_1",
        "parent": {"subscription_details": {"subscription": "sub_1"}},
    }
    send(client, app, event("invoice.payment_failed", failed))
    assert not premium()

    stripe_fake.subs["sub_1"] = sub(price="price_yearly", days=365)
    send(client, app, event("invoice.paid", {"id": "in_2", "subscription": "sub_1"}))
    assert premium()


def test_pass_lasts_90_days_and_a_second_one_stacks(app, client, auth, stripe_fake):
    paid = {
        "id": "cs_p1",
        "mode": "payment",
        "payment_status": "paid",
        "client_reference_id": "1",
        "customer": "cus_1",
    }
    send(client, app, event("checkout.session.completed", paid))
    first_end = acct().pass_until
    assert premium() and acct().plan is None  # plan is the subscription's
    assert abs((first_end - utcnow()) - timedelta(days=90)) < timedelta(minutes=1)

    # The success page reports the same checkout: no second 90 days.
    stripe_fake.sessions["cs_p1"] = paid
    res = client.post("/api/billing/sync", json={"session_id": "cs_p1"}, headers=auth)
    assert res.status_code == 200 and res.get_json()["billing"]["plan"] == "pass"
    assert acct().pass_until == first_end

    second = {**paid, "id": "cs_p2"}
    send(client, app, event("checkout.session.completed", second))
    assert acct().pass_until == first_end + timedelta(days=90)

    # 3 days before the end the dashboard is reminded; after it, free again.
    a = acct()
    a.pass_until = utcnow() + timedelta(days=2)
    db.session.commit()
    assert client.get("/api/billing/me", headers=auth).get_json()["billing"][
        "pass_ends_soon"
    ]
    a.pass_until = utcnow() - timedelta(seconds=1)
    db.session.commit()
    assert not premium()


def test_paying_in_another_currency_gives_the_same_premium(
    app, client, auth, stripe_fake
):
    """Adaptive Pricing: the buyer pays in euros or yen, Stripe keeps the session
    in USD and adds presentment_details. Premium only follows the plan and the
    status, never the amount or currency, even if a renewal is billed in euros
    or Stripe reports a localized price id (the plan then comes from metadata)."""
    eur = {"presentment_currency": "eur", "presentment_amount": 1849}
    stripe_fake.subs["sub_1"] = sub(currency="eur", presentment_details=eur)
    done = {
        "id": "cs_eur",
        "mode": "subscription",
        "subscription": "sub_1",
        "client_reference_id": "1",
        "customer": "cus_1",
        "currency": "usd",
        "amount_total": 1999,
        "presentment_details": eur,
    }
    assert (
        send(client, app, event("checkout.session.completed", done)).status_code == 200
    )
    assert premium() and acct().plan == "monthly"

    renewal = {
        "id": "in_eur",
        "subscription": "sub_1",
        "currency": "eur",
        "amount_paid": 1849,
    }
    assert send(client, app, event("invoice.paid", renewal)).status_code == 200
    assert premium() and acct().plan == "monthly"

    # A yearly plan whose item shows a price id we don't know.
    stripe_fake.subs["sub_1"] = sub(
        price="price_localized_eur",
        days=365,
        currency="eur",
        metadata={"user_id": "1", "plan": "yearly"},
    )
    send(client, app, event("customer.subscription.updated", {"id": "sub_1"}, "evt_y"))
    assert premium() and acct().plan == "yearly"


def test_a_pass_paid_in_yen_lasts_90_days(app, client, auth, stripe_fake):
    paid = {
        "id": "cs_jpy",
        "mode": "payment",
        "payment_status": "paid",
        "client_reference_id": "1",
        "customer": "cus_1",
        "currency": "usd",
        "amount_total": 4499,
        "presentment_details": {
            "presentment_currency": "jpy",
            "presentment_amount": 7012,
        },
    }
    assert (
        send(client, app, event("checkout.session.completed", paid)).status_code == 200
    )
    assert premium() and acct().pass_until is not None
    assert abs((acct().pass_until - utcnow()) - timedelta(days=90)) < timedelta(
        minutes=1
    )


def _monthly(app, client, stripe_fake, **extra):
    stripe_fake.subs["sub_1"] = sub(**extra)
    send(client, app, event("customer.subscription.updated", {"id": "sub_1"}))


def test_a_renewing_plan_points_to_manage_billing(app, client, auth, stripe_fake):
    _monthly(app, client, stripe_fake)
    res = client.post("/api/billing/checkout", json={"plan": "pass"}, headers=auth)
    assert res.status_code == 409
    assert "cancel it in Manage billing first" in res.get_json()["error"]
    res = client.post("/api/billing/checkout", json={"plan": "yearly"}, headers=auth)
    assert res.status_code == 409
    assert "switch between Monthly and Yearly" in res.get_json()["error"]


def test_a_pass_after_cancelling_waits_for_the_plan_to_end(
    app, client, auth, stripe_fake
):
    """T-209: Monthly cancelled (Stripe sets cancel_at), still paid for 30 days.
    The pass can be bought, starts when the month ends, and the old
    subscription's later events never shorten it."""
    _monthly(app, client, stripe_fake, cancel_at=int(time.time()) + 30 * DAY)
    sub_end = acct().premium_until
    res = client.post("/api/billing/checkout", json={"plan": "pass"}, headers=auth)
    assert res.status_code == 200 and stripe_fake.calls[-1][3]["mode"] == "payment"
    # Monthly and Yearly still go through Manage billing (renew or switch).
    res = client.post("/api/billing/checkout", json={"plan": "monthly"}, headers=auth)
    assert res.status_code == 409

    paid = {
        "id": "cs_after",
        "mode": "payment",
        "payment_status": "paid",
        "client_reference_id": "1",
        "customer": "cus_1",
    }
    send(client, app, event("checkout.session.completed", paid))
    assert acct().pass_until == sub_end + timedelta(days=90)
    me = client.get("/api/billing/me", headers=auth).get_json()["billing"]
    assert me["plan"] == "monthly" and me["cancel_at_period_end"] is True
    assert me["pass_until"] and not me["pass_ends_soon"]

    # A late update about the cancelled month changes nothing for the pass.
    _monthly(app, client, stripe_fake, cancel_at=int(time.time()) + 30 * DAY)
    assert acct().pass_until == sub_end + timedelta(days=90)

    # The month ends: Stripe deletes the subscription; the pass carries on.
    stripe_fake.subs["sub_1"] = sub(status="canceled", days=0)
    send(client, app, event("customer.subscription.deleted", {"id": "sub_1"}))
    assert premium()
    me = client.get("/api/billing/me", headers=auth).get_json()["billing"]
    assert me["plan"] == "pass" and me["pass_until"] is None
    assert me["premium_until"].startswith(
        (sub_end + timedelta(days=90)).isoformat()[:16]
    )


def test_a_second_pass_after_a_cancelled_plan_stacks(app, client, auth, stripe_fake):
    _monthly(app, client, stripe_fake, cancel_at=int(time.time()) + 10 * DAY)
    sub_end = acct().premium_until
    for cs in ("cs_a", "cs_b"):
        paid = {
            "id": cs,
            "mode": "payment",
            "payment_status": "paid",
            "client_reference_id": "1",
        }
        send(client, app, event("checkout.session.completed", paid))
    assert acct().pass_until == sub_end + timedelta(days=180)


# --- refunds (T-213): a pass refunded in full loses its days -------------------------


def _paid_pass(app, client, stripe_fake, cs: str, pi: str) -> None:
    paid = {
        "id": cs,
        "mode": "payment",
        "payment_status": "paid",
        "payment_intent": pi,
        "client_reference_id": "1",
        "customer": "cus_1",
    }
    stripe_fake.sessions[cs] = paid
    send(client, app, event("checkout.session.completed", paid))


def refunded(pi: str, full: bool = True, eid: str | None = None) -> dict:
    charge = {"id": f"ch_{pi}", "payment_intent": pi, "refunded": full}
    return event("charge.refunded", charge, eid)


def test_a_fully_refunded_pass_ends_premium(app, client, auth, stripe_fake):
    _paid_pass(app, client, stripe_fake, "cs_r1", "pi_r1")
    assert premium()
    assert send(client, app, refunded("pi_r1")).status_code == 200
    assert not premium()


def test_refunding_one_of_two_passes_takes_back_its_90_days(
    app, client, auth, stripe_fake
):
    _paid_pass(app, client, stripe_fake, "cs_r1", "pi_r1")
    _paid_pass(app, client, stripe_fake, "cs_r2", "pi_r2")
    both = acct().pass_until
    send(client, app, refunded("pi_r2"))
    assert acct().pass_until == both - timedelta(days=90) and premium()
    # Stripe reports the same refund again (another event): nothing more.
    send(client, app, refunded("pi_r2", eid="evt_again"))
    assert acct().pass_until == both - timedelta(days=90)


def test_partial_refunds_and_subscription_refunds_change_nothing(
    app, client, auth, stripe_fake
):
    _paid_pass(app, client, stripe_fake, "cs_r1", "pi_r1")
    end = acct().pass_until
    send(client, app, refunded("pi_r1", full=False))
    # A subscription invoice's charge has no Checkout pass behind it.
    send(client, app, refunded("pi_invoice"))
    assert acct().pass_until == end and premium()


def test_a_refund_for_a_pass_never_granted_takes_nothing(
    app, client, auth, stripe_fake
):
    _paid_pass(app, client, stripe_fake, "cs_r1", "pi_r1")
    end = acct().pass_until
    stripe_fake.sessions["cs_x"] = {
        "id": "cs_x",
        "mode": "payment",
        "payment_status": "unpaid",
        "payment_intent": "pi_x",
        "client_reference_id": "1",
    }
    send(client, app, refunded("pi_x"))
    assert acct().pass_until == end


def test_unpaid_pass_checkout_gives_nothing(app, client, auth, stripe_fake):
    pending = {
        "id": "cs_p",
        "mode": "payment",
        "payment_status": "unpaid",
        "client_reference_id": "1",
    }
    send(client, app, event("checkout.session.completed", pending))
    assert not premium()


def test_sync_refuses_someone_elses_checkout(client, auth, stripe_fake):
    stripe_fake.sessions["cs_x"] = {
        "id": "cs_x",
        "mode": "payment",
        "payment_status": "paid",
        "client_reference_id": "2",
    }
    res = client.post("/api/billing/sync", json={"session_id": "cs_x"}, headers=auth)
    assert res.status_code == 404 and not premium()


def test_out_of_order_events_follow_stripe_as_it_is_now(app, client, auth, stripe_fake):
    stripe_fake.subs["sub_1"] = sub(status="canceled")
    # A late "created" event arrives after the cancel: the re-read wins.
    send(client, app, event("customer.subscription.created", {"id": "sub_1"}))
    assert not premium()


# --- webhook safety -----------------------------------------------------------------


def test_webhook_refuses_a_bad_signature(app, client, stripe_fake):
    res = send(client, app, event("invoice.paid", {"id": "in_1"}), secret="whsec_wrong")
    assert res.status_code == 400
    res = client.post("/api/billing/webhook", data=b"{}")
    assert res.status_code == 400


def test_a_redelivered_event_changes_nothing(app, client, auth, stripe_fake):
    paid = {
        "id": "cs_p1",
        "mode": "payment",
        "payment_status": "paid",
        "client_reference_id": "1",
    }
    evt = event("checkout.session.completed", paid, "evt_same")
    assert send(client, app, evt).get_json() == {"ok": True}
    end = acct().pass_until
    assert end is not None
    assert send(client, app, evt).get_json()["duplicate"] is True
    assert acct().pass_until == end
    assert db.session.get(StripeEvent, "evt_same") is not None


def test_a_failed_event_is_not_marked_done(app, client, auth, stripe_fake):
    stripe_fake.fail = True
    res = send(
        client, app, event("customer.subscription.updated", {"id": "sub_1"}, "evt_f")
    )
    assert res.status_code == 500
    assert db.session.get(StripeEvent, "evt_f") is None  # Stripe sends it again


def test_webhook_works_with_payments_off(app, client, auth, stripe_fake):
    app.config["PAYMENTS"] = "off"
    stripe_fake.subs["sub_1"] = sub()
    assert (
        send(
            client, app, event("customer.subscription.created", {"id": "sub_1"})
        ).status_code
        == 200
    )
    assert acct().status == "active"


# --- Premium in use ---------------------------------------------------------------


def test_premium_skips_the_paywall(app, client, auth, docs, stripe_fake):
    stripe_fake.subs["sub_1"] = sub()
    send(client, app, event("customer.subscription.created", {"id": "sub_1"}))
    for _ in range(2):
        res = client.post(
            "/api/sessions", json={**docs, "duration_min": 45}, headers=auth
        )
        assert res.status_code == 201, res.get_json()


def test_portal(client, auth, stripe_fake):
    assert client.post("/api/billing/portal", headers=auth).status_code == 404
    client.post("/api/billing/checkout", json={"plan": "monthly"}, headers=auth)
    res = client.post("/api/billing/portal", headers=auth)
    assert res.get_json()["url"] == "https://billing.stripe.test/p"


# --- Delete my data -----------------------------------------------------------------


def delete_me(client, auth):
    return client.delete(
        "/api/auth/me", json={"password": "correct-horse"}, headers=auth
    )


def test_delete_my_data_cancels_the_subscription(app, client, auth, stripe_fake):
    stripe_fake.subs["sub_1"] = sub()
    send(client, app, event("customer.subscription.created", {"id": "sub_1"}))
    assert delete_me(client, auth).status_code == 200
    assert ("customers", "delete", ("cus_1",), None) in stripe_fake.calls
    assert stripe_fake.subs["sub_1"]["status"] == "canceled"
    assert db.session.get(User, 1) is None


def test_delete_my_data_waits_when_stripe_is_down(app, client, auth, stripe_fake):
    stripe_fake.subs["sub_1"] = sub()
    send(client, app, event("customer.subscription.created", {"id": "sub_1"}))
    stripe_fake.fail = True
    res = delete_me(client, auth)
    assert res.status_code == 503 and "Try again" in res.get_json()["error"]
    assert db.session.get(User, 1) is not None


def test_delete_without_stripe_history_never_calls_stripe(client, auth, stripe_fake):
    assert delete_me(client, auth).status_code == 200
    assert stripe_fake.calls == []


# --- production settings ------------------------------------------------------------


def test_production_refuses_payments_without_stripe_settings():
    from app import create_app
    from app.config import Config

    class Prod(Config):
        APP_ENV = "production"
        SECRET_KEY = "x" * 40
        JWT_SECRET_KEY = "y" * 40
        CORS_ORIGINS = ["https://www.intervox.site"]
        SQLALCHEMY_DATABASE_URI = "sqlite://"
        PAYMENTS = "test"
        STRIPE_SECRET_KEY = "sk_live_real"
        STRIPE_WEBHOOK_SECRET = ""

    with pytest.raises(RuntimeError) as err:
        create_app(Prod)
    assert "STRIPE_WEBHOOK_SECRET" in str(err.value)
    assert "test key" in str(err.value)
