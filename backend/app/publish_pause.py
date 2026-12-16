"""Per-user Redis publishing pauses; YouTube project quota remains separately global."""
from redis import Redis
from .config import get_settings

def _key(kind, user_id):
    if not user_id: raise ValueError("user_id is required for publishing pause state")
    return f"mediaflow:{kind}:user:{user_id}"

def _client(): return Redis.from_url(get_settings().redis_url, decode_responses=True)

def set_publish_pause(reason, seconds=None, user_id=None):
    client=_client(); key=_key("youtube:publish_pause", user_id)
    try:
        value=str(reason)[:200]
        if seconds is None: client.set(key,value)
        else:
            ttl=client.ttl(key)
            if not client.exists(key) or ttl < int(seconds): client.set(key,value,ex=max(1,int(seconds)))
    finally: client.close()

def record_network_publish_failure(user_id, threshold=3, window_seconds=120):
    client=_client(); key=_key("youtube:network_failures",user_id)
    try:
        count=client.incr(key)
        if count==1: client.expire(key,max(1,int(window_seconds)))
        return count>=max(1,int(threshold))
    finally: client.close()

def clear_network_publish_failures(user_id):
    client=_client()
    try: client.delete(_key("youtube:network_failures",user_id))
    finally: client.close()

def publish_pause_status(user_id):
    client=_client()
    try:
        reconnect=client.get(_key("google:reconnect_required",user_id))
        reason=client.get(_key("youtube:publish_pause",user_id))
        ttl=client.ttl(_key("youtube:publish_pause",user_id)) if reason else 0
        return {"paused":bool(reconnect or reason),"reason":reconnect or reason,"retry_after_seconds":max(0,ttl),"reconnect_required":bool(reconnect)}
    finally: client.close()

def set_reconnect_required(user_id, reason="Google authorization must be reconnected"):
    client=_client()
    try: client.set(_key("google:reconnect_required",user_id),str(reason)[:200])
    finally: client.close()

def clear_reconnect_required(user_id):
    client=_client()
    try: client.delete(_key("google:reconnect_required",user_id))
    finally: client.close()
