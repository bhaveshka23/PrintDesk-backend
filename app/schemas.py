from pydantic import BaseModel, EmailStr


class RegisterRequest(BaseModel):
    name: str
    email: EmailStr
    mobile: str
    password: str


class ShopRegisterRequest(BaseModel):
    shop_name: str
    owner_name: str
    email: EmailStr | None = None
    mobile: str
    address: str | None = None
    city: str | None = None
    state: str | None = None
    pincode: str | None = None


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    id: int
    name: str
    email: str
    mobile_no: str


class ShopOut(BaseModel):
    id: int
    shop_name: str
    owner_name: str
    status: str


class AuthResponse(BaseModel):
    message: str
    access_token: str
    token_type: str = "bearer"
    user: UserOut
    shop: ShopOut | None = None


class SubscriptionStatusOut(BaseModel):
    active: bool
    plan_name: str
    amount_inr: int
    status: str
    expires_at: str | None = None
    days_remaining: int = 0


class CreateOrderOut(BaseModel):
    order_id: str
    amount_paise: int
    currency: str
    key_id: str
    shop_name: str


class VerifyPaymentRequest(BaseModel):
    razorpay_order_id: str
    razorpay_payment_id: str
    razorpay_signature: str


class VerifyPaymentOut(BaseModel):
    success: bool
    message: str
    subscription: SubscriptionStatusOut
