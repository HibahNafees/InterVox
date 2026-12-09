"""Premium and free allowances, the core rules (T-204)."""

from datetime import timedelta

import pytest

from app.extensions import db
from app.models import Answer, BillingAccount, FreeUse, Question, Session, User
from app.models.base import utcnow
from app.services import billing
from app.services.billing import PaymentRequired


@pytest.fixture()
def on(app):
    app.config["PAYMENTS"] = "on"
    return app


def make_user(email="ada@example.com", name="Ada") -> User:
    user = User(email=email, name=name)
    db.session.add(user)
    db.session.commit()
    return user


def premium(user: User, plan="monthly", status="active", days=30) -> BillingAccount:
    acct = BillingAccount(
        user_id=user.id,
        stripe_customer_id=f"cus_{user.id}",
        plan=plan,
        status=status,
        premium_until=utcnow() + timedelta(days=days),
    )
    db.session.add(acct)
    db.session.commit()
    return acct


def test_every_allowance_lives_in_one_table():
    assert billing.FREE["interview"] == (1, 30)
    assert billing.FREE["reverse"] == (1, 15)
    for mode in ("pressure", "panel", "negotiation"):
        assert billing.FREE[mode] == (1, 15)
    assert billing.FREE["decoder"][0] == 3
    assert billing.FREE["retry"][0] == 3
    assert billing.FREE["lab"][0] == 0
    for one in (
        "debrief",
        "coding",
        "system_design",
        "gap_analysis",
        "cheat_sheet",
        "thank_you",
        "company_research",
        "questions_to_ask",
    ):
        assert billing.FREE[one] == (1, None)
    assert set(billing.LABELS) == set(billing.FREE)


def test_payments_off_changes_nothing(app):
    user = make_user()
    assert billing.mode() == "off"
    assert not billing.applies(user)
    for _ in range(5):
        assert billing.reserve(user, "interview", minutes=60) is False
    assert db.session.scalar(db.select(db.func.count()).select_from(FreeUse)) == 0


def test_unknown_payments_value_fails_safe(app):
    app.config["PAYMENTS"] = "maybe"
    assert billing.mode() == "off"
    assert not billing.applies(make_user())


def test_test_mode_applies_only_to_listed_testers(app):
    app.config["PAYMENTS"] = "test"
    app.config["PAYMENTS_TEST_EMAILS"] = {"tester@example.com"}
    tester = make_user("Tester@Example.com", "Tess")
    other = make_user("other@example.com", "Otto")
    assert billing.applies(tester)
    assert not billing.applies(other)
    assert billing.reserve(tester, "debrief")
    with pytest.raises(PaymentRequired):
        billing.reserve(tester, "debrief")
    for _ in range(3):
        assert billing.reserve(other, "debrief") is False


def test_admins_and_demo_accounts_never_pay(on):
    admin = make_user("admin@example.com", "Admin")
    demo = make_user("coach@demo.intervox.invalid", "Morgan")
    demo.is_demo = True
    db.session.commit()
    for user in (admin, demo):
        assert billing.exempt(user)
        assert not billing.applies(user)
        assert billing.reserve(user, "lab") is False
        assert billing.reserve(user, "interview", minutes=60) is False


def test_free_use_then_payment_required_with_a_clear_message(on):
    user = make_user()
    assert billing.reserve(user, "interview", minutes=10)
    with pytest.raises(PaymentRequired) as err:
        billing.reserve(user, "interview", minutes=10)
    assert err.value.feature == "interview"
    assert err.value.message == (
        "You've used your free interview. Upgrade to Premium to keep practicing."
    )


def test_three_free_decodes_and_retries(on):
    user = make_user()
    for feature in ("decoder", "retry"):
        for _ in range(3):
            assert billing.reserve(user, feature)
        with pytest.raises(PaymentRequired) as err:
            billing.reserve(user, feature)
        assert "your 3 free" in err.value.message


def test_offset_counts_uses_made_elsewhere(on):
    user = make_user()
    billing.reserve(user, "decoder", offset=2)
    with pytest.raises(PaymentRequired):
        billing.reserve(user, "decoder", offset=2)


def test_chat_lab_is_premium_only(on):
    user = make_user()
    with pytest.raises(PaymentRequired) as err:
        billing.reserve(user, "lab")
    assert err.value.message == "Chat Lab is part of Premium. Upgrade to use it."
    premium(user)
    assert billing.reserve(user, "lab") is False


def test_free_sessions_have_a_length_limit(on):
    user = make_user()
    with pytest.raises(PaymentRequired) as err:
        billing.reserve(user, "interview", minutes=45)
    assert "up to 30 minutes" in err.value.message
    with pytest.raises(PaymentRequired) as err:
        billing.reserve(user, "pressure", minutes=20)
    assert "up to 15 minutes" in err.value.message
    # A refused length takes no free use.
    assert billing.reserve(user, "interview", minutes=30)
    assert billing.reserve(user, "reverse", minutes=15)


def test_release_gives_a_use_back_but_never_below_zero(on):
    user = make_user()
    billing.reserve(user, "debrief")
    billing.release(user.id, "debrief")
    assert billing.used(user.id, "debrief") == 0
    billing.release(user.id, "debrief")
    assert billing.used(user.id, "debrief") == 0
    assert billing.reserve(user, "debrief")


def test_the_last_free_use_cannot_be_taken_twice(on):
    """The reservation is one conditional UPDATE: a second taker gets no row."""
    user = make_user()
    billing.reserve(user, "retry", n=2)
    taken = [
        db.session.execute(
            db.update(FreeUse)
            .where(
                FreeUse.user_id == user.id,
                FreeUse.feature == "retry",
                FreeUse.used + 1 <= 3,
            )
            .values(used=FreeUse.used + 1)
            .execution_options(synchronize_session=False)
        ).rowcount
        for _ in range(2)
    ]
    db.session.commit()
    assert taken == [1, 0]
    assert billing.used(user.id, "retry") == 3


def test_premium_users_reserve_nothing(on):
    user = make_user()
    premium(user)
    assert billing.is_premium(user)
    for _ in range(5):
        assert billing.reserve(user, "interview", minutes=60) is False
    assert billing.summary(user)["allowances"] is None


def test_lapsed_premium_goes_back_to_free_allowances(on):
    user = make_user()
    acct = premium(user)
    acct.status = "past_due"
    db.session.commit()
    assert not billing.is_premium(user)
    acct.status = "active"
    acct.premium_until = utcnow() - timedelta(minutes=1)
    db.session.commit()
    assert not billing.is_premium(user)
    assert billing.reserve(user, "interview", minutes=10)


def test_pass_lasts_until_its_end_then_expires(on):
    user = make_user()
    acct = premium(user, plan="pass", status="paid", days=90)
    assert billing.is_premium(user)
    later = utcnow() + timedelta(days=90, minutes=1)
    assert not billing.premium_active(acct, now=later)
    assert billing.premium_active(acct, now=utcnow() + timedelta(days=89))


def test_pass_reminder_three_days_before_the_end(on):
    user = make_user()
    acct = premium(user, plan="pass", status="paid", days=10)
    assert billing.summary(user)["pass_ends_soon"] is False
    acct.premium_until = utcnow() + timedelta(days=2, hours=23)
    db.session.commit()
    s = billing.summary(user)
    assert s["pass_ends_soon"] is True and s["plan"] == "pass"


def test_past_usage_counts_toward_the_allowance(on):
    user = make_user()
    s = Session(
        user_id=user.id,
        mode="standard",
        duration_min=10,
        status="completed",
        started_at=utcnow(),
        plan_json={
            "sections": [{"name": "Code", "module": "coding"}],
            "thank_you": {"subject": "Thanks"},
        },
    )
    db.session.add(s)
    db.session.flush()
    q = Question(session_id=s.id, section="Code", order_no=1, text="Reverse a list")
    db.session.add(q)
    db.session.flush()
    for attempt in (1, 2):
        db.session.add(Answer(question_id=q.id, transcript="ok", attempt_no=attempt))
    db.session.commit()

    assert billing.history(user.id, "interview") == 1
    assert billing.history(user.id, "coding") == 1
    assert billing.history(user.id, "retry") == 1
    assert billing.history(user.id, "thank_you") == 1
    for feature in ("interview", "coding", "thank_you"):
        with pytest.raises(PaymentRequired):
            billing.reserve(user, feature)
    assert billing.reserve(user, "retry", n=2)
    left = billing.allowances(user)
    assert left["retry"]["left"] == 0 and left["decoder"]["left"] == 3


def test_panel_with_pressure_counts_as_both(on):
    user = make_user()
    db.session.add(
        Session(
            user_id=user.id,
            mode="panel",
            duration_min=10,
            status="completed",
            started_at=utcnow(),
            plan_json={"pressure_start": 3},
        )
    )
    db.session.commit()
    assert billing.history(user.id, "panel") == 1
    assert billing.history(user.id, "pressure") == 1
    assert billing.history(user.id, "interview") == 0


def test_budget_exemption(app):
    admin = make_user("admin@example.com", "Admin")
    user = make_user()
    payer = make_user("payer@example.com", "Pat")
    premium(payer)
    # Off: everyone stays under the budget, exactly as before.
    assert not any(billing.budget_exempt(u) for u in (admin, user, payer))
    app.config["PAYMENTS"] = "on"
    assert billing.budget_exempt(admin)
    assert billing.budget_exempt(payer)
    assert not billing.budget_exempt(user)
    assert not billing.budget_exempt(None)
