import hmac
import os
from datetime import datetime, timezone

from dotenv import load_dotenv
from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth_utils import create_access_token, decode_access_token
from app.database.database import SessionLocal
from app.models import Payment, Shop, Subscription, User

router = APIRouter(prefix="/api/admin", tags=["admin"])


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


class AdminLoginRequest(BaseModel):
    email: str
    password: str


def verify_admin_token(authorization: str | None) -> dict:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid admin authorization token.",
        )
    token = authorization.split(" ", 1)[1]
    payload = decode_access_token(token)
    if not payload or payload.get("role") != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required.",
        )
    return payload


@router.post("/login")
def admin_login(payload: AdminLoginRequest):
    load_dotenv(override=True)
    admin_email = os.getenv("ADMIN_EMAIL", "").strip().lower()
    admin_password = os.getenv("ADMIN_PASSWORD", "").strip()

    if not admin_email or not admin_password:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="ADMIN_EMAIL and ADMIN_PASSWORD are not configured in backend .env.",
        )

    email_ok = hmac.compare_digest(payload.email.strip().lower(), admin_email)
    pass_ok = hmac.compare_digest(payload.password, admin_password)
    if not (email_ok and pass_ok):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid admin email or password.",
        )

    token = create_access_token({"sub": "admin", "email": admin_email, "role": "admin"})
    return {
        "access_token": token,
        "token_type": "bearer",
        "email": admin_email,
    }


@router.get("/overview")
def get_admin_overview(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    verify_admin_token(authorization)

    now = datetime.now(timezone.utc)
    users = db.query(User).order_by(User.id.desc()).all()
    shops = db.query(Shop).all()
    subscriptions = db.query(Subscription).order_by(Subscription.expires_at.desc()).all()
    payments = db.query(Payment).filter(Payment.status == "paid").all()

    shops_by_user: dict[int, Shop] = {s.user_id: s for s in shops}
    latest_sub_by_shop: dict[int, Subscription] = {}
    for sub in subscriptions:
        if sub.shop_id not in latest_sub_by_shop:
            latest_sub_by_shop[sub.shop_id] = sub

    paid_by_shop: dict[int, int] = {}
    total_revenue_paise = 0
    for p in payments:
        total_revenue_paise += p.amount_paise
        paid_by_shop[p.shop_id] = paid_by_shop.get(p.shop_id, 0) + p.amount_paise

    active_subscriptions = 0
    user_rows = []

    for u in users:
        shop = shops_by_user.get(u.id)
        sub = latest_sub_by_shop.get(shop.id) if shop else None

        sub_active = False
        days_remaining = 0
        expires_at_iso = None
        if sub:
            exp = sub.expires_at
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            expires_at_iso = exp.isoformat()
            sub_active = sub.status == "active" and exp > now
            if sub_active:
                active_subscriptions += 1
                days_remaining = max(0, (exp - now).days)

        user_rows.append(
            {
                "id": u.id,
                "name": u.name,
                "email": u.email,
                "mobile_no": u.mobile_no,
                "is_email_verified": bool(u.is_email_verified),
                "created_at": u.created_at.isoformat() if u.created_at else None,
                "shop": (
                    {
                        "id": shop.id,
                        "shop_name": shop.shop_name,
                        "owner_name": shop.owner_name,
                        "email": shop.email,
                        "mobile_no": shop.mobile_no,
                        "address": shop.address,
                        "city": shop.city,
                        "state": shop.state,
                        "pincode": shop.pincode,
                        "status": shop.status,
                    }
                    if shop
                    else None
                ),
                "subscription": {
                    "active": sub_active,
                    "plan_name": sub.plan_name if sub else "none",
                    "status": "active" if sub_active else ("expired" if sub else "inactive"),
                    "amount_inr": (sub.amount_paise // 100) if sub else 0,
                    "expires_at": expires_at_iso,
                    "days_remaining": days_remaining,
                    "total_paid_inr": (paid_by_shop.get(shop.id, 0) // 100) if shop else 0,
                },
            }
        )

    return {
        "stats": {
            "total_users": len(users),
            "total_shops": len(shops),
            "active_subscriptions": active_subscriptions,
            "total_revenue_inr": total_revenue_paise // 100,
        },
        "users": user_rows,
    }


@router.delete("/users/{user_id}")
def delete_inactive_user(
    user_id: int,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    verify_admin_token(authorization)

    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found.",
        )

    shop = db.query(Shop).filter(Shop.user_id == user.id).first()
    if shop:
        now = datetime.now(timezone.utc)
        subs = db.query(Subscription).filter(Subscription.shop_id == shop.id).all()
        for sub in subs:
            exp = sub.expires_at
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if sub.status == "active" and exp > now:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Cannot delete a user with an active subscription.",
                )

    db.delete(user)
    db.commit()
    return {"deleted": True, "user_id": user_id, "message": "Inactive user deleted."}
