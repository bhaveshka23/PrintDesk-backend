import base64
import hashlib
import hmac
import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.auth_utils import decode_access_token
from app.database.database import SessionLocal
from app.models import Payment, Shop, Subscription
from app.schemas import (
    CreateOrderOut,
    SubscriptionStatusOut,
    VerifyPaymentOut,
    VerifyPaymentRequest,
)

router = APIRouter(prefix="/api/subscription", tags=["subscription"])

SUBSCRIPTION_AMOUNT_PAISE = 40000  # ₹400/month
SUBSCRIPTION_DAYS = 30


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_current_shop(authorization: str | None, db: Session) -> Shop:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid authorization token.",
        )

    token = authorization.split(" ", 1)[1]
    token_data = decode_access_token(token)
    if not token_data or "sub" not in token_data:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token.",
        )

    user_id = int(token_data["sub"])
    shop = db.query(Shop).filter(Shop.user_id == user_id).first()
    if not shop:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No shop registered for this account.",
        )
    return shop


def _build_status(sub: Subscription | None) -> SubscriptionStatusOut:
    now = datetime.now(timezone.utc)
    if not sub:
        return SubscriptionStatusOut(
            active=False,
            plan_name="monthly_400",
            amount_inr=400,
            status="inactive",
            expires_at=None,
            days_remaining=0,
        )

    expires_at = sub.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)

    is_active = sub.status in ("active", "trial") and expires_at > now
    days_remaining = max(0, (expires_at - now).days) if is_active else 0

    return SubscriptionStatusOut(
        active=is_active,
        plan_name=sub.plan_name,
        amount_inr=sub.amount_paise // 100,
        status="trial" if (is_active and sub.status == "trial") else ("active" if is_active else "expired"),
        expires_at=expires_at.isoformat(),
        days_remaining=days_remaining,
    )


@router.get("/status", response_model=SubscriptionStatusOut)
def get_subscription_status(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    shop = get_current_shop(authorization, db)
    sub = (
        db.query(Subscription)
        .filter(Subscription.shop_id == shop.id)
        .order_by(Subscription.expires_at.desc())
        .first()
    )
    return _build_status(sub)


@router.post("/create-order", response_model=CreateOrderOut)
def create_razorpay_order(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    shop = get_current_shop(authorization, db)

    key_id = os.getenv("RAZORPAY_KEY_ID", "").strip()
    key_secret = os.getenv("RAZORPAY_KEY_SECRET", "").strip()
    if not key_id or not key_secret:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Razorpay credentials are not configured on the server.",
        )

    payload = json.dumps(
        {
            "amount": SUBSCRIPTION_AMOUNT_PAISE,
            "currency": "INR",
            "receipt": f"printdesk_shop_{shop.id}_{int(datetime.now(timezone.utc).timestamp())}",
            "notes": {
                "shop_id": str(shop.id),
                "shop_name": shop.shop_name,
                "plan": "monthly_400",
            },
        }
    ).encode("utf-8")

    auth_token = base64.b64encode(f"{key_id}:{key_secret}".encode("utf-8")).decode("utf-8")
    req = urllib.request.Request(
        "https://api.razorpay.com/v1/orders",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Basic {auth_token}",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            order_data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        error_body = exc.read().decode("utf-8", errors="ignore")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to create Razorpay order: {error_body}",
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Unable to reach Razorpay: {exc}",
        ) from exc

    payment = Payment(
        shop_id=shop.id,
        razorpay_order_id=order_data["id"],
        amount_paise=SUBSCRIPTION_AMOUNT_PAISE,
        currency="INR",
        status="created",
    )
    db.add(payment)
    db.commit()

    return CreateOrderOut(
        order_id=order_data["id"],
        amount_paise=SUBSCRIPTION_AMOUNT_PAISE,
        currency="INR",
        key_id=key_id,
        shop_name=shop.shop_name,
    )


@router.post("/verify-payment", response_model=VerifyPaymentOut)
def verify_razorpay_payment(
    payload: VerifyPaymentRequest,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    shop = get_current_shop(authorization, db)

    key_secret = os.getenv("RAZORPAY_KEY_SECRET", "").strip()
    if not key_secret:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Razorpay credentials are not configured on the server.",
        )

    payment = (
        db.query(Payment)
        .filter(
            Payment.razorpay_order_id == payload.razorpay_order_id,
            Payment.shop_id == shop.id,
        )
        .first()
    )
    if not payment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Payment order not found for this shop.",
        )

    if payment.status == "paid":
        existing_sub = (
            db.query(Subscription)
            .filter(Subscription.shop_id == shop.id)
            .order_by(Subscription.expires_at.desc())
            .first()
        )
        return VerifyPaymentOut(
            success=True,
            message="Payment already verified.",
            subscription=_build_status(existing_sub),
        )

    expected_signature = hmac.new(
        key_secret.encode("utf-8"),
        f"{payload.razorpay_order_id}|{payload.razorpay_payment_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(expected_signature, payload.razorpay_signature):
        payment.status = "failed"
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid payment signature. Verification failed.",
        )

    payment.razorpay_payment_id = payload.razorpay_payment_id
    payment.razorpay_signature = payload.razorpay_signature
    payment.status = "paid"

    now = datetime.now(timezone.utc)
    latest_sub = (
        db.query(Subscription)
        .filter(Subscription.shop_id == shop.id)
        .order_by(Subscription.expires_at.desc())
        .first()
    )

    start_base = now
    if latest_sub:
        exp = latest_sub.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp > now:
            start_base = exp

    new_sub = Subscription(
        shop_id=shop.id,
        plan_name="monthly_400",
        amount_paise=SUBSCRIPTION_AMOUNT_PAISE,
        status="active",
        starts_at=now,
        expires_at=start_base + timedelta(days=SUBSCRIPTION_DAYS),
    )
    db.add(new_sub)
    db.commit()
    db.refresh(new_sub)

    return VerifyPaymentOut(
        success=True,
        message="Subscription activated for 30 days.",
        subscription=_build_status(new_sub),
    )
