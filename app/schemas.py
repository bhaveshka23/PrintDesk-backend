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
