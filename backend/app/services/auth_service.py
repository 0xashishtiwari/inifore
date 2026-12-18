"""Authentication business logic: registration and credential checks."""

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.core.security import get_dummy_hash, hash_password, verify_password
from app.models.user import User

logger = get_logger(__name__)


class EmailAlreadyRegisteredError(Exception):
    """Raised when registering an email that is already taken."""


class InvalidCredentialsError(Exception):
    """Raised when email/password do not match any account."""


def _normalise_email(email: str) -> str:
    """Lower-case emails so uniqueness is case-insensitive in practice."""
    return email.strip().lower()


def register_user(db: Session, email: str, password: str) -> User:
    """Create and persist a new user with an Argon2-hashed password.

    Raises:
        EmailAlreadyRegisteredError: If the email is already registered.
    """
    normalised = _normalise_email(email)
    existing = db.scalar(select(User).where(User.email == normalised))
    if existing is not None:
        logger.warning("Registration rejected: email already registered")
        raise EmailAlreadyRegisteredError

    user = User(email=normalised, password_hash=hash_password(password))
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        # Race with a concurrent registration of the same email.
        db.rollback()
        logger.warning("Registration rejected: email already registered")
        raise EmailAlreadyRegisteredError from exc
    db.refresh(user)
    logger.info("User registered", extra={"user_id": str(user.id)})
    return user


def authenticate_user(db: Session, email: str, password: str) -> User:
    """Return the user if ``email``/``password`` match, else raise.

    The same error is raised for an unknown email and a wrong password,
    and a dummy verification runs for unknown emails, so the login
    endpoint does not reveal which emails are registered.
    """
    user = db.scalar(select(User).where(User.email == _normalise_email(email)))
    if user is None:
        verify_password(password, get_dummy_hash())  # timing equalisation
        logger.warning("Login failed: invalid credentials")
        raise InvalidCredentialsError
    if not verify_password(password, user.password_hash):
        logger.warning("Login failed: invalid credentials")
        raise InvalidCredentialsError
    logger.info("User logged in", extra={"user_id": str(user.id)})
    return user
