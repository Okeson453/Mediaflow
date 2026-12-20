"""Provision and reconcile the accounts configured for this deployment."""

from sqlalchemy import select

from .models import User
from .security import hash_password, is_email_allowed, normalize_email, verify_password


def sync_configured_accounts(db, settings):
    """Ensure only configured accounts remain active and sync their passwords.

    The bootstrap administrator keeps its own password. Allowlisted users share
    SHARED_LOGIN_PASSWORD; changes to that value take effect on the next start.
    """
    admin_email = normalize_email(settings.bootstrap_admin_email)
    accounts = {}
    if admin_email and settings.bootstrap_admin_password:
        accounts[admin_email] = settings.bootstrap_admin_password

    for email in (settings.allowed_user_emails or "").split(","):
        normalized = normalize_email(email)
        if normalized and normalized not in accounts and settings.shared_login_password:
            accounts[normalized] = settings.shared_login_password

    changed = False
    for email, password in accounts.items():
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            db.add(User(email=email, password_hash=hash_password(password), is_active=True))
            changed = True
            continue

        if not user.is_active:
            user.is_active = True
            changed = True
        try:
            password_matches = verify_password(password, user.password_hash)
        except (TypeError, ValueError):
            password_matches = False
        if not password_matches:
            user.password_hash = hash_password(password)
            changed = True

    for user in db.scalars(select(User)).all():
        should_be_active = is_email_allowed(user.email, settings)
        if user.is_active != should_be_active:
            user.is_active = should_be_active
            changed = True

    if changed:
        db.commit()
