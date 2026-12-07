from datetime import datetime, timezone

from fastapi import APIRouter, Cookie, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from auth import (
    SESSION_COOKIE,
    SESSION_LIFETIME,
    create_session,
    delete_session,
    get_current_user,
    hash_password,
    verify_password,
)
from database import get_db
from models import User
from schemas import UserCreate, UserLogin, UserOut


router = APIRouter(prefix="/api/auth", tags=["auth"])


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(SESSION_LIFETIME.total_seconds()),
        httponly=True,
        samesite="lax",
    )


@router.post("/signup", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def signup(
    user: UserCreate,
    response: Response,
    db: Session = Depends(get_db),
) -> User:
    db_user = User(
        full_name=user.full_name.strip(),
        email=user.email.strip().lower(),
        password_hash=hash_password(user.password),
        created_at=datetime.now(timezone.utc).replace(tzinfo=None),
    )
    db.add(db_user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )
    db.refresh(db_user)
    _set_session_cookie(response, create_session(db, db_user))
    return db_user


@router.post("/login", response_model=UserOut)
def login(
    credentials: UserLogin,
    response: Response,
    db: Session = Depends(get_db),
) -> User:
    user = db.scalar(
        select(User).where(User.email == credentials.email.strip().lower())
    )
    if user is None or not verify_password(credentials.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
        )
    _set_session_cookie(response, create_session(db, user))
    return user


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    response: Response,
    session: str | None = Cookie(default=None, alias=SESSION_COOKIE),
    db: Session = Depends(get_db),
) -> None:
    delete_session(db, session)
    response.delete_cookie(SESSION_COOKIE)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)) -> User:
    return user
