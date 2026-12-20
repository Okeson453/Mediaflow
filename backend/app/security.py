from datetime import datetime,timedelta,timezone
import jwt
from jwt import InvalidTokenError
from passlib.context import CryptContext
from fastapi import Depends,HTTPException
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session
from sqlalchemy import select
from .config import get_settings
from .db import get_db
from .models import User
pwd=CryptContext(schemes=["bcrypt"],deprecated="auto")
oauth=OAuth2PasswordBearer(tokenUrl="/api/auth/login")
def normalize_email(email): return (email or "").strip().lower()
def allowed_user_emails(settings=None):
    settings=settings or get_settings()
    return {normalize_email(email) for email in (settings.allowed_user_emails or "").split(",") if normalize_email(email)}
def is_email_allowed(email,settings=None):
    settings=settings or get_settings()
    normalized=normalize_email(email)
    return bool(normalized and (normalized==normalize_email(settings.bootstrap_admin_email) or normalized in allowed_user_emails(settings)))
def hash_password(p): return pwd.hash(p)
def verify_password(p,h): return pwd.verify(p,h)
def token_for(uid):
    s=get_settings()
    return jwt.encode({"sub":uid,"exp":datetime.now(timezone.utc)+timedelta(minutes=s.jwt_expire_minutes)},s.jwt_secret,algorithm="HS256")
def current_user(token:str=Depends(oauth),db:Session=Depends(get_db)):
    try: uid=jwt.decode(token,get_settings().jwt_secret,algorithms=["HS256"]).get("sub")
    except InvalidTokenError: uid=None
    user=db.get(User,uid) if uid else None
    if not user or not user.is_active or not is_email_allowed(user.email): raise HTTPException(401,"Invalid credentials")
    return user
