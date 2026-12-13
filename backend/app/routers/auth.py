"""Authentication routes."""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

from .. import login_throttle
from ..database import get_db
from ..models import User
from ..schemas import Token, UserOut
from ..security import create_access_token, get_current_user, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/token", response_model=Token)
def login(request: Request, form: OAuth2PasswordRequestForm = Depends(),
          db: Session = Depends(get_db)):
    ip = request.client.host if request.client else None
    wait = login_throttle.retry_after(ip, form.username)
    if wait:
        raise HTTPException(
            status_code=429, headers={"Retry-After": str(wait)},
            detail=f"Too many failed sign-in attempts. Try again in {max(1, (wait + 59) // 60)} min.")
    user = db.query(User).filter(User.email == form.username).first()
    if not user or not verify_password(form.password, user.hashed_password):
        login_throttle.record_failure(ip, form.username)
        raise HTTPException(status_code=401, detail="Incorrect email or password")
    login_throttle.record_success(ip, form.username)
    if not user.is_active:
        raise HTTPException(status_code=403, detail="User disabled")
    return Token(access_token=create_access_token(user.email, user.role))


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user
