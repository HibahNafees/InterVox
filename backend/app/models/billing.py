"""Premium plans and free allowances (T-204). No card data is ever stored here:
Stripe Checkout and the Customer Portal handle cards."""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from ..extensions import db
from .base import created_at_column, utcnow


class BillingAccount(db.Model):
    """A user's Stripe customer and Premium state. The subscription (plan,
    status, premium_until = its period end) and the 3-Month Pass (pass_until)
    are kept apart, so neither can cut the other short (T-209). Premium while
    either one runs."""

    __tablename__ = "billing_accounts"

    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    stripe_customer_id: Mapped[str | None] = mapped_column(
        String(64), unique=True, nullable=True
    )
    # The subscription's plan: "monthly" or "yearly".
    plan: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Stripe's subscription status.
    status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    stripe_subscription_id: Mapped[str | None] = mapped_column(
        String(64), unique=True, nullable=True
    )
    # When the subscription's paid period ends.
    premium_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # When the 3-Month Pass (or passes, stacked) ends. A pass bought while a
    # cancelled subscription still runs starts when that subscription ends.
    pass_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cancel_at_period_end: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )


class FreeUse(db.Model):
    """Lifetime free uses taken per feature (billing.FREE holds the allowances)."""

    __tablename__ = "free_uses"

    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    feature: Mapped[str] = mapped_column(String(32), primary_key=True)
    used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class StripeEvent(db.Model):
    """Webhook events already handled, so a redelivered event changes nothing."""

    __tablename__ = "stripe_events"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    type: Mapped[str] = mapped_column(String(64), nullable=False)
    received_at: Mapped[datetime] = created_at_column()
