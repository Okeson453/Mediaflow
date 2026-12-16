import pytest
from fastapi import HTTPException
from app.services.urls import validate_url,url_hash
def test_rejects_non_facebook():
    with pytest.raises(HTTPException): validate_url("https://example.com/a")
def test_hash_stable(): assert url_hash("https://facebook.com/x")==url_hash("https://facebook.com/x")

def test_rejects_nonstandard_https_port():
    with pytest.raises(HTTPException):
        validate_url("https://www.facebook.com:8443/watch/?v=123", resolve=False)
