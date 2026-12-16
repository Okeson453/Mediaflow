import pytest
from app.services.egress import host_is_approved, validate_public_host


def _answer(ip):
    return [(None, None, None, None, (ip, 0))]


def test_egress_allowlist_uses_dns_label_boundaries():
    assert host_is_approved("www.facebook.com")
    assert host_is_approved("video.xx.fbcdn.net")
    assert not host_is_approved("facebook.com.attacker.example")
    assert not host_is_approved("evilfbcdn.net")


@pytest.mark.parametrize("address", ["127.0.0.1", "10.1.2.3", "169.254.1.2", "192.168.1.1", "::1", "fc00::1"])
def test_egress_rejects_non_global_dns_answers(address):
    with pytest.raises(ValueError):
        validate_public_host("www.facebook.com", resolver=lambda host: _answer(address))


def test_egress_rejects_mixed_public_and_private_dns_answers():
    def mixed(host):
        return _answer("157.240.1.35") + _answer("127.0.0.1")
    with pytest.raises(ValueError):
        validate_public_host("www.facebook.com", resolver=mixed)


def test_egress_accepts_public_facebook_answer():
    assert validate_public_host("www.facebook.com", resolver=lambda host: _answer("157.240.1.35")) == {"157.240.1.35"}
