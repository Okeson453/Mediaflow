import os
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("APP_SECRET_KEY", "test-app-secret-key-0123456789")
os.environ.setdefault("JWT_SECRET", "test-jwt-secret-0123456789abcdef")
os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/mediaflow-auth-tests-unused.db")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from fastapi import HTTPException

from app.accounts import sync_configured_accounts
from app.db import Base
from app.models import User
from app import security
from app.security import is_email_allowed, verify_password


def _settings(**overrides):
    values = {
        "bootstrap_admin_email": "admin@example.test",
        "bootstrap_admin_password": "unique-admin-password",
        "allowed_user_emails": "Alice@example.test, bob@example.test",
        "shared_login_password": "team-shared-password",
        "jwt_secret": "test-jwt-secret-0123456789abcdef",
        "jwt_expire_minutes": 720,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _database():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return engine


def test_configured_users_are_normalized_provisioned_and_passwords_rotate():
    engine = _database()
    settings = _settings()
    with Session(engine) as db:
        sync_configured_accounts(db, settings)
        users = {user.email: user for user in db.scalars(select(User)).all()}
        assert set(users) == {"admin@example.test", "alice@example.test", "bob@example.test"}
        assert all(user.is_active for user in users.values())
        assert verify_password("unique-admin-password", users["admin@example.test"].password_hash)
        assert verify_password("team-shared-password", users["alice@example.test"].password_hash)

        settings.shared_login_password = "rotated-shared-password"
        sync_configured_accounts(db, settings)
        assert verify_password("rotated-shared-password", users["alice@example.test"].password_hash)
        assert not verify_password("team-shared-password", users["alice@example.test"].password_hash)
        assert verify_password("unique-admin-password", users["admin@example.test"].password_hash)
    engine.dispose()


def test_removing_allowlisted_user_revokes_account_and_readding_reactivates_it():
    engine = _database()
    settings = _settings()
    with Session(engine) as db:
        sync_configured_accounts(db, settings)
        settings.allowed_user_emails = "alice@example.test"
        sync_configured_accounts(db, settings)
        bob = db.scalar(select(User).where(User.email == "bob@example.test"))
        assert bob is not None and not bob.is_active
        assert not is_email_allowed(" Bob@example.test ", settings)
        assert is_email_allowed("ADMIN@example.test", settings)

        settings.allowed_user_emails = "alice@example.test, BOB@example.test"
        sync_configured_accounts(db, settings)
        assert bob.is_active
        assert verify_password(settings.shared_login_password, bob.password_hash)
    engine.dispose()


def test_unset_allowlist_does_not_leave_old_non_admin_accounts_authorized():
    settings = _settings(allowed_user_emails=None)
    assert is_email_allowed("admin@example.test", settings)
    assert not is_email_allowed("alice@example.test", settings)


def test_allowlist_removal_invalidates_an_already_issued_session(monkeypatch):
    settings = _settings(allowed_user_emails="alice@example.test")
    monkeypatch.setattr(security, "get_settings", lambda: settings)
    user = SimpleNamespace(id="user-1", email="bob@example.test", is_active=True)

    class FakeDatabase:
        def get(self, model, user_id):
            return user if user_id == user.id else None

    token = security.token_for(user.id)
    with pytest.raises(HTTPException) as error:
        security.current_user(token=token, db=FakeDatabase())
    assert error.value.status_code == 401
