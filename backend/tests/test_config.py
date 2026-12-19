import pytest
from pydantic import ValidationError
from app.config import Settings


def test_production_rejects_default_bootstrap_password():
    with pytest.raises(ValidationError, match="BOOTSTRAP_ADMIN_PASSWORD"):
        Settings(app_env="production", app_secret_key="a" * 32, jwt_secret="b" * 32,
                 token_encryption_key="c" * 44, google_redirect_uri="https://example.com/callback")


def test_production_accepts_explicit_secrets():
    settings = Settings(app_env="production", app_secret_key="a" * 32, jwt_secret="b" * 32,
                        bootstrap_admin_password="a-strong-unique-password",
                        token_encryption_key="c" * 44,
                        google_redirect_uri="https://example.com/callback",
                        frontend_origin="https://mediaflow.example")
    assert settings.app_env == "production"


def test_production_rejects_local_frontend_oauth_return_origin():
    with pytest.raises(ValidationError, match="FRONTEND_ORIGIN.*localhost"):
        Settings(app_env="production", app_secret_key="a" * 32, jwt_secret="b" * 32,
                 bootstrap_admin_password="a-strong-unique-password",
                 token_encryption_key="c" * 44,
                 google_redirect_uri="https://example.com/callback",
                 frontend_origin="http://localhost:5173")


def test_production_rejects_frontend_origin_with_path():
    with pytest.raises(ValidationError, match="FRONTEND_ORIGIN must contain only"):
        Settings(app_env="production", app_secret_key="a" * 32, jwt_secret="b" * 32,
                 bootstrap_admin_password="a-strong-unique-password",
                 token_encryption_key="c" * 44,
                 google_redirect_uri="https://example.com/callback",
                 frontend_origin="https://mediaflow.example/settings")


def test_production_rejects_non_global_frontend_ip():
    with pytest.raises(ValidationError, match="FRONTEND_ORIGIN.*non-loopback"):
        Settings(app_env="production", app_secret_key="a" * 32, jwt_secret="b" * 32,
                 bootstrap_admin_password="a-strong-unique-password",
                 token_encryption_key="c" * 44,
                 google_redirect_uri="https://example.com/callback",
                 frontend_origin="https://127.0.0.2:5173")
