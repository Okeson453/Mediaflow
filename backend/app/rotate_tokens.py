"""Re-encrypt stored OAuth tokens with the configured active Fernet key."""
from sqlalchemy import select
from .db import SessionLocal
from .models import OAuthConnection, VideoSegment
from .services.crypto import decrypt,encrypt,needs_rotation

def main():
    db=SessionLocal(); changed=0
    try:
        for row in db.scalars(select(OAuthConnection)).yield_per(100):
            if needs_rotation(row.encrypted_token):
                row.encrypted_token=encrypt(decrypt(row.encrypted_token)); changed+=1
                if changed % 100 == 0: db.commit()
        for segment in db.scalars(select(VideoSegment)).yield_per(100):
            for field in ("drive_resumable_uri", "youtube_resumable_uri"):
                value=getattr(segment,field)
                if value and needs_rotation(value):
                    setattr(segment,field,encrypt(decrypt(value)))
                    changed+=1
            if changed and changed % 100 == 0: db.commit()
        db.commit()
        print(f"Rotated {changed} OAuth and resumable-session ciphertext(s)")
    except Exception:
        db.rollback(); raise
    finally: db.close()
if __name__=="__main__": main()
