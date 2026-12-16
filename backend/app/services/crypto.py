"""Versioned Fernet encryption with legacy-key compatibility and rotation support."""
import json
from cryptography.fernet import Fernet, InvalidToken
from ..config import get_settings

def _keyring():
    settings=get_settings()
    keys={}
    if settings.token_encryption_keys:
        try: keys.update({str(k):str(v) for k,v in json.loads(settings.token_encryption_keys).items()})
        except (ValueError,TypeError) as exc: raise RuntimeError("TOKEN_ENCRYPTION_KEYS must be a JSON object of key IDs to Fernet keys") from exc
    if settings.token_encryption_key:
        keys.setdefault("legacy",settings.token_encryption_key)
        if not settings.token_encryption_keys:
            keys.setdefault(settings.token_encryption_active_key_id,settings.token_encryption_key)
    if not keys: raise RuntimeError("TOKEN_ENCRYPTION_KEY or TOKEN_ENCRYPTION_KEYS is required")
    for kid,key in keys.items():
        try: Fernet(key.encode())
        except Exception as exc: raise RuntimeError(f"Invalid Fernet key configured for key ID {kid}") from exc
    active=settings.token_encryption_active_key_id
    if active not in keys: raise RuntimeError("TOKEN_ENCRYPTION_ACTIVE_KEY_ID is not present in TOKEN_ENCRYPTION_KEYS")
    return keys,active

def encrypt(value):
    keys,active=_keyring()
    token=Fernet(keys[active].encode()).encrypt(value.encode()).decode()
    return f"{active}:{token}"

def decrypt(value):
    keys,active=_keyring()
    if ":" in value:
        kid,token=value.split(":",1)
        if kid not in keys: raise RuntimeError(f"OAuth token uses unavailable encryption key ID: {kid}")
        return Fernet(keys[kid].encode()).decrypt(token.encode()).decode()
    # Legacy V1 tokens were raw Fernet values encrypted with TOKEN_ENCRYPTION_KEY.
    legacy=get_settings().token_encryption_key
    candidates=[legacy] if legacy else []
    candidates.extend(key for key in keys.values() if key not in candidates)
    for key in candidates:
        try: return Fernet(key.encode()).decrypt(value.encode()).decode()
        except InvalidToken: continue
    raise RuntimeError("Legacy OAuth token could not be decrypted; retain its original Fernet key during rotation")

def needs_rotation(value):
    if ":" not in value: return True
    kid=value.split(":",1)[0]
    return kid != _keyring()[1]
