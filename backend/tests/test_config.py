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
                        google_redirect_uri="https://example.com/callback")
    assert settings.app_env == "production"
