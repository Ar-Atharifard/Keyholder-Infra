"""Recovery checks must preserve credentials while allowing live account labels."""

import base64

from tests.check_lab_application import proxy_uris


def subscription(*uris: str):
    return 200, base64.b64encode("\n".join(uris).encode()), {}


def test_account_information_label_can_change_without_changing_profiles():
    profile = "vless://test-account@192.0.2.1:443?security=reality#Lab"
    information = "vless://00000000-0000-4000-8000-000000000000@127.0.0.1:1"
    before = subscription(profile, information + "#100D%20LEFT")
    after = subscription(profile, information + "#99D%20LEFT")
    assert proxy_uris(before) == proxy_uris(after) == [profile]


def test_changed_proxy_credentials_are_not_ignored():
    before = subscription("vless://original@192.0.2.1:443?security=reality#Lab")
    after = subscription("vless://replaced@192.0.2.1:443?security=reality#Lab")
    assert proxy_uris(before) != proxy_uris(after)


def test_information_only_or_failed_subscription_is_not_accepted():
    assert not proxy_uris(subscription("vless://00000000-0000-4000-8000-000000000000@127.0.0.1:1"))
    assert not proxy_uris((404, b"not found", {}))
