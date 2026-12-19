"""Google OAuth transport helpers that avoid broken ambient egress proxies."""


def google_token_request():
    """Build a Google auth Request isolated from HTTP(S)_PROXY environment vars.

    Mediaflow's controlled source-download egress proxy is configured separately
    and remains in use by the downloader and Facebook URL resolver.
    """
    import requests
    from google.auth.transport.requests import Request

    session = requests.Session()
    session.trust_env = False
    return Request(session=session)


def disable_google_oauth_environment_proxy(flow):
    """Prevent requests-oauthlib token exchange from inheriting proxy variables."""
    flow.oauth2session.trust_env = False


def apply_google_callback_scope(flow, granted_scope):
    """Match the token-response scope to Google's callback scope parameter.

    With include_granted_scopes enabled, Google can return the user's existing
    grants in addition to the scopes requested by this authorization attempt.
    Google may also report the legacy `email` alias in the front-channel callback
    while the token response uses the canonical userinfo.email scope.
    """
    if granted_scope:
        normalized = []
        for scope in granted_scope.split():
            if scope == "email":
                scope = "https://www.googleapis.com/auth/userinfo.email"
            if scope not in normalized:
                normalized.append(scope)
        flow.oauth2session.scope = normalized


def google_api_http(credentials):
    """Build an authenticated Google API transport without environment proxies."""
    import httplib2
    from google_auth_httplib2 import AuthorizedHttp

    direct_http = httplib2.Http(proxy_info=None)
    return AuthorizedHttp(credentials, http=direct_http)
