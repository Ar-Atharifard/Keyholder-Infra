import pytest

from scripts import marzban_node_scope as scope


def test_scopes_remote_config_and_user_updates_without_mutating_the_panel(monkeypatch):
    monkeypatch.setattr(scope, "load_policy", lambda: {"3": frozenset({"domestic"})})
    config = {
        "dns": {"tag": "TRUSTED_DNS"},
        "inbounds": [
            {"tag": "domestic", "settings": {"clients": ["shared-user"]}},
            {"tag": "foreign", "privateKey": "foreign-key"},
        ],
        "routing": {
            "rules": [
                {"inboundTag": ["domestic", "foreign"], "outboundTag": "direct"},
                {"inboundTag": ["foreign"], "outboundTag": "blocked"},
                {"inboundTag": ["TRUSTED_DNS"], "outboundTag": "dns"},
            ]
        },
    }

    scoped = scope.for_node(config, 3)
    assert [inbound["tag"] for inbound in scoped["inbounds"]] == ["domestic"]
    assert [rule["inboundTag"] for rule in scoped["routing"]["rules"]] == [
        ["domestic"],
        ["TRUSTED_DNS"],
    ]
    assert len(config["inbounds"]) == 2
    assert config["routing"]["rules"][0]["inboundTag"] == ["domestic", "foreign"]
    assert scope.allows(3, "domestic")
    assert not scope.allows(3, "foreign")
    with pytest.raises(ValueError, match="scope"):
        scope.for_node(config, 4)
