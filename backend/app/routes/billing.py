"""/api/billing: prices, Checkout, the Customer Portal and Stripe's webhook (T-204).

Every route but the webhook is a plain 404 while payments don't apply to the
caller (PAYMENTS=off, or not a tester with PAYMENTS=test), so nothing about
billing shows until it's switched on.
"""

from flask import Blueprint, abort, current_app, jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required, verify_jwt_in_request
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import StripeEvent, User
from ..services import billing, stripe_billing
from ..services.stripe_billing import BillingError

bp = Blueprint("billing", __name__)


@bp.errorhandler(BillingError)
def billing_error(err: BillingError):
    db.session.rollback()
    return jsonify(error=err.message), err.status


def _user() -> User:
    """The signed-in account, if payments apply to it; a 404 otherwise."""
    user = db.session.get(User, int(get_jwt_identity()))
    if not billing.applies(user):
        abort(404)
    return user


def _origin() -> str:
    """Where Stripe sends the user back: the website they came from, if it's ours."""
    allowed = current_app.config["CORS_ORIGINS"]
    origin = (request.headers.get("Origin") or "").rstrip("/")
    return origin if origin in allowed else allowed[0].rstrip("/")


@bp.get("/plans")
def plans():
    mode = billing.mode()
    if mode == "off":
        abort(404)
    if mode == "test":  # testers only: other accounts and visitors see nothing
        verify_jwt_in_request(optional=True)
        identity = get_jwt_identity()
        user = db.session.get(User, int(identity)) if identity else None
        if not billing.applies(user):
            abort(404)
    return jsonify(plans=stripe_billing.plans())


@bp.get("/me")
@jwt_required()
def me():
    user = _user()
    return jsonify(billing=billing.summary(user, billing.offsets(user)))


@bp.post("/checkout")
@jwt_required()
def checkout():
    user = _user()
    plan = str((request.get_json(silent=True) or {}).get("plan") or "")
    return jsonify(url=stripe_billing.checkout(user, plan, _origin()))


@bp.post("/portal")
@jwt_required()
def portal():
    return jsonify(url=stripe_billing.portal(_user(), _origin()))


@bp.post("/sync")
@jwt_required()
def sync():
    user = _user()
    session_id = str((request.get_json(silent=True) or {}).get("session_id") or "")
    if not session_id.startswith("cs_"):
        return jsonify(error="That checkout wasn't found"), 404
    stripe_billing.sync_checkout(user, session_id)
    db.session.commit()
    return jsonify(billing=billing.summary(user, billing.offsets(user)))


@bp.post("/webhook")
def webhook():
    event = stripe_billing.verify(
        request.get_data(), request.headers.get("Stripe-Signature")
    )
    event_id = str(event.get("id") or "")
    if not event_id:
        return jsonify(error="Bad payload"), 400
    if db.session.get(StripeEvent, event_id) is not None:
        return jsonify(ok=True, duplicate=True)
    try:
        stripe_billing.handle_event(event)
        db.session.add(StripeEvent(id=event_id, type=str(event.get("type"))[:64]))
        db.session.commit()
    except IntegrityError:
        db.session.rollback()  # the same event, handled by a parallel delivery
        return jsonify(ok=True, duplicate=True)
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Stripe webhook %s failed", event.get("type"))
        return jsonify(error="Not handled; send it again"), 500
    return jsonify(ok=True)
