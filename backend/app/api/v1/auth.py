"""Authentication routes: register, login, and current-user profile.

Endpoints are plain ``def`` so FastAPI runs the blocking database and
Argon2 work in its threadpool instead of on the event loop. Passwords
and tokens are never logged or returned (except the access token
itself, in the login response to the authenticated client).
"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import create_access_token
from app.models.user import User
from app.schemas.auth import (
    LoginRequest,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)
from app.services.auth_service import (
    EmailAlreadyRegisteredError,
    InvalidCredentialsError,
    authenticate_user,
    register_user,
)

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
def register(
    request: RegisterRequest,
    db: Session = Depends(get_db),  # noqa: B008
) -> User:
    """Register a new user (201), or 409 if the email is taken."""
    try:
        return register_user(db, email=request.email, password=request.password)
    except EmailAlreadyRegisteredError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        ) from None


@router.post("/login", response_model=TokenResponse)
def login(
    request: LoginRequest,
    db: Session = Depends(get_db),  # noqa: B008
) -> TokenResponse:
    """Authenticate and issue a JWT access token (401 on bad credentials)."""
    try:
        user = authenticate_user(db, email=request.email, password=request.password)
    except InvalidCredentialsError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None

    settings = get_settings()
    return TokenResponse(
        access_token=create_access_token(subject=user.id),
        token_type="bearer",
        expires_in=settings.access_token_expire_minutes * 60,
    )


@router.get("/me", response_model=UserResponse)
def get_me(
    current_user: User = Depends(get_current_user),  # noqa: B008
) -> User:
    """Return the currently authenticated user (requires a valid token)."""
    return current_user
