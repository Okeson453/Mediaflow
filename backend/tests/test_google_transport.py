import sys
import types

from app.services.google_transport import (
    apply_google_callback_scope,
    disable_google_oauth_environment_proxy,
    google_api_http,
    google_token_request,
)


def test_google_oauth_flow_does_not_inherit_environment_proxies():
    flow = types.SimpleNamespace(oauth2session=types.SimpleNamespace(trust_env=True))

    disable_google_oauth_environment_proxy(flow)

    assert flow.oauth2session.trust_env is False


def test_google_callback_scope_matches_token_response_after_email_alias_normalization():
    import json
    from oauthlib.oauth2.rfc6749.parameters import parse_token_response

    flow = types.SimpleNamespace(oauth2session=types.SimpleNamespace(scope=["requested-scope"]))
    granted = (
        "email https://www.googleapis.com/auth/drive.file "
        "https://www.googleapis.com/auth/userinfo.email "
        "https://www.googleapis.com/auth/youtube.readonly"
    )

    apply_google_callback_scope(flow, granted)

    assert flow.oauth2session.scope == [
        "https://www.googleapis.com/auth/userinfo.email",
        "https://www.googleapis.com/auth/drive.file",
        "https://www.googleapis.com/auth/youtube.readonly",
    ]
    token_response = json.dumps({
        "access_token": "dummy-token",
        "token_type": "Bearer",
        "scope": (
            "https://www.googleapis.com/auth/userinfo.email "
            "https://www.googleapis.com/auth/drive.file "
            "https://www.googleapis.com/auth/youtube.readonly"
        ),
    })
    parsed = parse_token_response(token_response, scope=flow.oauth2session.scope)
    assert parsed["access_token"] == "dummy-token"


def test_google_token_refresh_uses_no_proxy_requests_session(monkeypatch):
    created = {}

    class FakeSession:
        trust_env = True

    class FakeRequest:
        def __init__(self, session):
            created["session"] = session

    requests_module = types.ModuleType("requests")
    requests_module.Session = FakeSession
    google = types.ModuleType("google")
    google.__path__ = []
    auth = types.ModuleType("google.auth")
    auth.__path__ = []
    transport = types.ModuleType("google.auth.transport")
    transport.__path__ = []
    request_module = types.ModuleType("google.auth.transport.requests")
    request_module.Request = FakeRequest
    monkeypatch.setitem(sys.modules, "requests", requests_module)
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.auth", auth)
    monkeypatch.setitem(sys.modules, "google.auth.transport", transport)
    monkeypatch.setitem(sys.modules, "google.auth.transport.requests", request_module)

    result = google_token_request()

    assert isinstance(result, FakeRequest)
    assert created["session"].trust_env is False


def test_google_api_http_disables_httplib2_environment_proxy(monkeypatch):
    created = {}

    class FakeHttp:
        def __init__(self, proxy_info):
            created["proxy_info"] = proxy_info

    class FakeAuthorizedHttp:
        def __init__(self, credentials, http):
            created["credentials"] = credentials
            created["http"] = http

    httplib2_module = types.ModuleType("httplib2")
    httplib2_module.Http = FakeHttp
    auth_httplib2_module = types.ModuleType("google_auth_httplib2")
    auth_httplib2_module.AuthorizedHttp = FakeAuthorizedHttp
    monkeypatch.setitem(sys.modules, "httplib2", httplib2_module)
    monkeypatch.setitem(sys.modules, "google_auth_httplib2", auth_httplib2_module)

    credentials = object()
    result = google_api_http(credentials)

    assert isinstance(result, FakeAuthorizedHttp)
    assert created["credentials"] is credentials
    assert created["proxy_info"] is None
