import re

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.database.postgres.dao.user import UserRepository
from src.database.postgres.tables.core import User, UserRole
from src.interfaces.dependencies.auth import UserDep
from src.interfaces.dependencies.database import SessionDep
from src.logic.auth import AuthService, DuplicateUserError, InvalidCredentialsError

router = APIRouter(prefix="/auth", tags=["auth"])


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        email = value.strip().lower()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
            raise ValueError("Invalid email")
        return email


class LoginCredentials(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(max_length=320)
    password: str = Field(max_length=128)


class UserResponse(BaseModel):
    id: int
    email: str
    role: UserRole
    onboarding_completed: bool
    intro_completed: bool
    main_story_completed: bool


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


@router.post("/register", response_model=UserResponse, status_code=201)
def register(data: Credentials, session: SessionDep) -> User:
    try:
        return AuthService(UserRepository(session)).register(data.email, data.password)
    except DuplicateUserError as exc:
        raise HTTPException(status_code=409, detail="Email already registered") from exc


@router.post("/login", response_model=TokenResponse)
def login(data: LoginCredentials, session: SessionDep) -> TokenResponse:
    try:
        token = AuthService(UserRepository(session)).login(
            data.email.strip().lower(), data.password
        )
    except InvalidCredentialsError as exc:
        raise HTTPException(status_code=401, detail="Invalid credentials") from exc
    return TokenResponse(access_token=token)


@router.get("/me", response_model=UserResponse)
def me(user: UserDep) -> User:
    return user


@router.put("/me/onboarding-complete", response_model=UserResponse)
def complete_onboarding(user: UserDep, session: SessionDep) -> User:
    """Mark the account-level introduction as seen; repeated calls are safe."""
    if not user.onboarding_completed:
        user.onboarding_completed = True
        session.commit()
        session.refresh(user)
    return user
