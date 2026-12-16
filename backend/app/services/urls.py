import hashlib,ipaddress,socket
from concurrent.futures import TimeoutError as FutureTimeout
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse
from fastapi import HTTPException
ALLOWED={"facebook.com","www.facebook.com","m.facebook.com","web.facebook.com","fb.watch"}
def validate_url(raw, resolve=True):
    p=urlparse(raw.strip())
    try: port=p.port
    except ValueError as exc: raise HTTPException(422,"Invalid Facebook URL port") from exc
    if p.scheme!="https" or not p.hostname or p.username or p.password or port not in (None,443): raise HTTPException(422,"HTTPS Facebook URL on port 443 required")
    host=p.hostname.lower().rstrip(".")
    if host not in ALLOWED: raise HTTPException(422,"Only approved Facebook hosts are allowed")
    path = p.path.lower().rstrip("/")
    is_short_link = host == "fb.watch" and bool(path.strip("/"))
    is_share_link = host in {"facebook.com", "www.facebook.com", "m.facebook.com", "web.facebook.com"} and path.startswith("/share/v/") and bool(path.removeprefix("/share/v/").strip("/"))
    is_watch_link = path == "/watch" and bool(parse_qs(p.query).get("v"))
    is_video_path = any(part in path for part in ("/videos/", "/video/", "/reel/"))
    if not (is_short_link or is_share_link or is_watch_link or is_video_path):
        raise HTTPException(422,"A direct Facebook video or Facebook share URL is required; profile, page, group, and collection URLs are not supported")
    if resolve:
      resolve_host(host)
    return canonicalize_facebook_url(raw)

def resolve_host(host):
    try:
        for r in socket.getaddrinfo(host,None):
            ip=ipaddress.ip_address(r[4][0])
            if not ip.is_global: raise HTTPException(422,"Non-public source address blocked")
    except socket.gaierror: raise HTTPException(422,"Unable to resolve source")
    return True

def canonicalize_facebook_url(raw):
    """Normalize equivalent direct Facebook video URL forms before deduplication.

    Facebook watch/video/reel paths expose a stable numeric or opaque video ID.
    fb.watch short links retain their stable short code until Facebook resolves it;
    they are intentionally not guessed to be the underlying numeric video ID.
    """
    p = urlparse(raw.strip())
    host = (p.hostname or "").lower().rstrip(".")
    path = p.path.rstrip("/") or "/"
    query = parse_qs(p.query)
    video_id = None
    if host in {"facebook.com", "www.facebook.com", "m.facebook.com", "web.facebook.com"}:
        if path.lower() == "/watch":
            values = query.get("v", [])
            video_id = values[0] if values else None
        else:
            parts = [part for part in path.split("/") if part]
            for marker in ("videos", "video", "reel"):
                if marker in [part.lower() for part in parts]:
                    idx = [part.lower() for part in parts].index(marker)
                    if idx + 1 < len(parts):
                        candidate = parts[idx + 1]
                        video_id = candidate if candidate.isalnum() else None
                    break
    if video_id:
        return f"https://www.facebook.com/watch/?v={video_id}"
    if host == "fb.watch":
        code = path.strip("/").split("/")[0]
        if not code:
            raise HTTPException(422, "Facebook short video URL is missing its video code")
        return f"https://fb.watch/{code}/"
    # Keep only content-bearing query parameters for unsupported path variants.
    return urlunparse(("https", "www.facebook.com", path, "", "", ""))

def url_hash(url):
    canonical = canonicalize_facebook_url(url)
    return hashlib.sha256(canonical.encode()).hexdigest()


def resolve_fb_watch_video_url(raw, proxy, timeout_seconds=10):
    """Resolve a short link only through the allowlisted Facebook egress proxy.

    The proxy validates every redirect request and destination IP. If the final
    URL is not an approved Facebook video page, fail closed instead of hashing
    a possibly unrelated short code.
    """
    import httpx
    if not proxy:
        raise HTTPException(503, "Facebook short-link resolution requires the controlled egress proxy")
    try:
        with httpx.Client(proxy=proxy, follow_redirects=True, max_redirects=5,
                          timeout=httpx.Timeout(timeout_seconds)) as client:
            request=client.build_request("GET", raw, headers={"Range":"bytes=0-0"})
            response=client.send(request, stream=True)
            try:
                final_url=str(response.url)
                if response.status_code >= 400:
                    raise HTTPException(422, "Facebook short link could not be resolved")
            finally:
                response.close()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, "Facebook short-link redirect could not be safely resolved") from exc
    parsed=urlparse(final_url)
    final_host=(parsed.hostname or "").lower().rstrip(".")
    if final_host not in ALLOWED or final_host == "fb.watch":
        raise HTTPException(422, "Facebook short link did not resolve to an approved Facebook video page")
    canonical=validate_url(final_url, resolve=False)
    if urlparse(canonical).hostname != "www.facebook.com":
        raise HTTPException(422, "Facebook short link did not resolve to a canonical video ID")
    return canonical

def resolve_host_bounded(host, timeout_seconds, executor):
    """Resolve a host with a bounded wait using a caller-owned fixed-size executor."""
    future = executor.submit(resolve_host, host)
    try:
        return future.result(timeout=timeout_seconds)
    except FutureTimeout as exc:
        future.cancel()
        raise HTTPException(504, "Facebook host DNS resolution timed out") from exc
