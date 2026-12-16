"""Bounded persistence cadence for high-frequency upload progress callbacks."""
import time

class ProgressCommitThrottle:
    """Persist progress at most every 3s or 32 MiB, with forced checkpoints."""
    def __init__(self, commit, interval_seconds=3.0, byte_interval=32*1024*1024):
        self.commit=commit
        self.interval=interval_seconds
        self.byte_interval=byte_interval
        self.last_at=None
        self.last_bytes=0
        self.last_uri=None

    def update(self, sent, uri=None, force=False):
        now=time.monotonic()
        sent=int(sent or 0)
        changed_uri=uri != self.last_uri
        if force or self.last_at is None or changed_uri or now-self.last_at>=self.interval or sent-self.last_bytes>=self.byte_interval:
            self.commit()
            self.last_at=now
            self.last_bytes=sent
            self.last_uri=uri
            return True
        return False
