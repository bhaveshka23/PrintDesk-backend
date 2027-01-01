from datetime import datetime, timedelta, timezone
from fastapi import Depends, FastAPI, Header, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.auth_utils import create_access_token, decode_access_token, hash_password, verify_password
from app.database.database import Base, SessionLocal, engine
from app.models import Shop, Subscription, User
from app.rate_limit import rate_limit

Base.metadata.create_all(bind=engine)
from app.admin_routes import router as admin_router
from app.password_reset_routes import router as password_reset_router
from app.schemas import AuthResponse, LoginRequest, RegisterRequest, ShopOut, ShopRegisterRequest, UserOut
from app.subscription_routes import router as subscription_router

app = FastAPI(title="PrintDesk API")
app.include_router(subscription_router)
app.include_router(admin_router)
app.include_router(password_reset_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://printdesk.neuronexdevelopers.com",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_origin_regex=".*",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@app.get("/health")
def health_check(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    return {"status": "ok", "database": "connected"}


@app.post("/api/auth/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED, dependencies=[Depends(rate_limit(30, 60))])
def register(payload: RegisterRequest, db: Session = Depends(get_db)):
    email = payload.email.strip().lower()

    existing_user = db.query(User).filter(User.email == email).first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An account with this email already exists.",
        )

    user = User(
        name=payload.name.strip(),
        email=email,
        mobile_no=payload.mobile.strip(),
        password=hash_password(payload.password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    return AuthResponse(
        message="User account created. Please register your shop.",
        access_token=create_access_token({"sub": str(user.id), "email": user.email}),
        user=UserOut(
            id=user.id,
            name=user.name,
            email=user.email,
            mobile_no=user.mobile_no,
        ),
        shop=None,
    )


@app.post("/api/shops/register", response_model=ShopOut, status_code=status.HTTP_201_CREATED)
def register_shop(
    payload: ShopRegisterRequest,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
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
    existing_shop = db.query(Shop).filter(Shop.user_id == user_id).first()
    if existing_shop:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A shop is already registered for this account.",
        )

    shop = Shop(
        user_id=user_id,
        shop_name=payload.shop_name.strip(),
        owner_name=payload.owner_name.strip(),
        email=payload.email.strip().lower() if payload.email else None,
        mobile_no=payload.mobile.strip(),
        address=payload.address.strip() if payload.address else None,
        city=payload.city.strip() if payload.city else None,
        state=payload.state.strip() if payload.state else None,
        pincode=payload.pincode.strip() if payload.pincode else None,
        status="active",
    )
    db.add(shop)
    db.flush()

    now = datetime.now(timezone.utc)
    trial_sub = Subscription(
        shop_id=shop.id,
        plan_name="trial_5d",
        amount_paise=0,
        status="trial",
        starts_at=now,
        expires_at=now + timedelta(days=5),
    )
    db.add(trial_sub)
    db.commit()
    db.refresh(shop)

    return ShopOut(
        id=shop.id,
        shop_name=shop.shop_name,
        owner_name=shop.owner_name,
        status=shop.status,
    )


@app.post("/api/auth/login", response_model=AuthResponse, dependencies=[Depends(rate_limit(60, 60))])
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    email = payload.email.strip().lower()

    user = db.query(User).filter(User.email == email).first()
    if not user or not verify_password(payload.password, user.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Email or password is incorrect.",
        )

    shop = db.query(Shop).filter(Shop.user_id == user.id).first()

    return AuthResponse(
        message="Login successful.",
        access_token=create_access_token({"sub": str(user.id), "email": user.email}),
        user=UserOut(
            id=user.id,
            name=user.name,
            email=user.email,
            mobile_no=user.mobile_no,
        ),
        shop=(
            ShopOut(
                id=shop.id,
                shop_name=shop.shop_name,
                owner_name=shop.owner_name,
                status=shop.status,
            )
            if shop
            else None
        ),
    )
