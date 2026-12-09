"""Premium and the free allowances (T-204).

PAYMENTS decides who the paywall applies to:
  off   nobody (the default: the app works exactly as before)
  test  only accounts in PAYMENTS_TEST_EMAILS (Stripe test keys)
  on    every account
Admins (ADMIN_EMAILS) and demo accounts never pay and never see a paywall.

Everyone else gets FREE[feature] lifetime uses per feature, counted from their past
usage too, then needs Premium. A use is reserved with one conditional UPDATE before
any Fire call, so two tabs can't both take the last one; a failed call gives it back.
"""

from datetime import datetime, timedelta

from flask import current_app
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import (
    Answer,
    BillingAccount,
    Debrief,
    Document,
    FreeUse,
    GapAnalysis,
    JdAnalysis,
    JdDecode,
    Question,
    Session,
    User,
)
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


def premium_active(acct: BillingAccount | None, now: datetime | None = None) -> bool:
    if acct is None or acct.premium_until is None:
        return False
    if acct.premium_until <= (now or utcnow()):
        return False
    return acct.plan == "pass" or acct.status in SUBSCRIPTION_OK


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


# --- past usage ----------------------------------------------------------------


def _sessions(user_id: int) -> list[Session]:
    return db.session.scalars(db.select(Session).filter_by(user_id=user_id)).all()


def _hands_on_rounds(user_id: int, module: str) -> int:
    """Main questions answered in the user's coding (or system design) sections."""
    count = 0
    for s in _sessions(user_id):
        names = {
            sec.get("name")
            for sec in (s.plan_json or {}).get("sections", [])
            if sec.get("module") == module
        }
        if not names:
            continue
        count += db.session.scalar(
            db.select(func.count(func.distinct(Question.id)))
            .join(Answer, Answer.question_id == Question.id)
            .where(
                Question.session_id == s.id,
                Question.section.in_(names),
                Question.follow_up_of_id.is_(None),
            )
        )
    return count


def history(user_id: int, feature: str) -> int:
    """Uses of a feature before free allowances were counted (seeds free_uses)."""
    if feature in ("interview", "reverse", "pressure", "panel", "negotiation"):
        n = 0
        for s in _sessions(user_id):
            if s.started_at is None and s.mode != "reverse":
                continue
            pressured = s.mode == "pressure" or bool(
                (s.plan_json or {}).get("pressure_start")
            )
            if feature == "interview" and s.mode == "standard":
                n += 1
            elif feature == "pressure" and pressured:
                n += 1
            elif feature == s.mode and feature != "pressure":
                n += 1
        return n
    if feature == "debrief":
        return db.session.scalar(
            db.select(func.count(Debrief.id)).filter_by(user_id=user_id)
        )
    if feature == "decoder":
        return db.session.scalar(
            db.select(func.count(JdDecode.id)).filter_by(user_id=user_id)
        )
    if feature == "retry":
        return db.session.scalar(
            db.select(func.count(Answer.id))
            .join(Question, Question.id == Answer.question_id)
            .join(Session, Session.id == Question.session_id)
            .where(Session.user_id == user_id, Answer.attempt_no > 1)
        )
    if feature == "gap_analysis":
        return db.session.scalar(
            db.select(func.count(GapAnalysis.id)).filter_by(user_id=user_id)
        )
    if feature == "thank_you":
        return sum(
            1 for s in _sessions(user_id) if (s.plan_json or {}).get("thank_you")
        )
    if feature == "cheat_sheet":
        return sum(
            1 for s in _sessions(user_id) if (s.plan_json or {}).get("cheat_sheet_used")
        )
    if feature == "questions_to_ask":
        rows = db.session.scalars(
            db.select(JdAnalysis.decoder_json)
            .join(Document, Document.id == JdAnalysis.document_id)
            .where(Document.user_id == user_id)
        ).all()
        return sum(1 for r in rows if (r or {}).get("questions_to_ask"))
    if feature in ("coding", "system_design"):
        return _hands_on_rounds(user_id, feature)
    # company_research is cached per site with no owner; lab was never free.
    return 0


# --- reserving free uses ---------------------------------------------------------


def _ensure_row(user_id: int, feature: str) -> None:
    if db.session.get(FreeUse, (user_id, feature)) is not None:
        return
    seed = history(user_id, feature)
    try:
        with db.session.begin_nested():
            db.session.add(FreeUse(user_id=user_id, feature=feature, used=seed))
    except IntegrityError:
        pass  # another request made it first
    db.session.commit()


def used(user_id: int, feature: str) -> int:
    row = db.session.get(FreeUse, (user_id, feature))
    return row.used if row is not None else history(user_id, feature)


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


def require(user: User | None, feature: str, offset: int = 0) -> None:
    """Raise PaymentRequired unless a use is left, without taking one."""
    if not paywalled(user):
        return
    if used(user.id, feature) + offset >= FREE[feature][0]:
        raise PaymentRequired(feature)


def user_of(user_id: int | None) -> User | None:
    return db.session.get(User, user_id) if user_id is not None else None


# --- what the website shows ------------------------------------------------------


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
    premium = premium_active(acct)
    ends = acct.premium_until if acct is not None else None
    pass_ends_soon = bool(
        premium
        and acct.plan == "pass"
        and ends - utcnow() <= timedelta(days=PASS_REMINDER_DAYS)
    )
    return {
        "mode": mode(),
        "premium": premium,
        "plan": acct.plan if premium else None,
        "status": acct.status if acct is not None else None,
        "premium_until": ends.isoformat() + "Z" if premium and ends else None,
        "cancel_at_period_end": bool(acct and acct.cancel_at_period_end),
        "pass_ends_soon": pass_ends_soon,
        "has_customer": bool(acct and acct.stripe_customer_id),
        "allowances": None if premium else allowances(user, offsets),
    }
