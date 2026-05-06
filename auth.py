"""Upload-only credential gate (starter phase)."""
from __future__ import annotations

import bcrypt
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import UploaderAllowlist


def hash_password(plain: str) -> str:
    return bcrypt.hashpw(plain.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except Exception:
        return False


def authenticate_uploader(db: Session, username: str, password: str) -> UploaderAllowlist | None:
    user = db.get(UploaderAllowlist, username)
    if not user or not user.active:
        return None
    if not verify_password(password, user.password_hash):
        return None
    return user


def current_uploader(request: Request, db: Session = Depends(get_db)) -> UploaderAllowlist:
    username = request.session.get("uploader_username")
    if not username:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Login required.")
    user = db.get(UploaderAllowlist, username)
    if not user or not user.active:
        request.session.clear()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Account inactive.")
    return user


def current_admin(uploader: UploaderAllowlist = Depends(current_uploader)) -> UploaderAllowlist:
    if not uploader.is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin only.")
    return uploader


def optional_uploader(request: Request, db: Session = Depends(get_db)) -> UploaderAllowlist | None:
    username = request.session.get("uploader_username")
    if not username:
        return None
    user = db.get(UploaderAllowlist, username)
    if not user or not user.active:
        return None
    return user


def can_edit_engagement(user: UploaderAllowlist | None, engagement) -> bool:
    """Admin can edit any engagement; non-admins can only edit ones they created."""
    if user is None:
        return False
    if user.is_admin:
        return True
    return engagement.created_by_username == user.username


def can_edit_asset(user: UploaderAllowlist | None, asset) -> bool:
    """Admin can edit any asset; non-admins can only edit ones they uploaded."""
    if user is None:
        return False
    if user.is_admin:
        return True
    return asset.uploaded_by_username == user.username
