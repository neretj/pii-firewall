"""Expired mappings leave the resolver's memory too (issue #12)."""
from __future__ import annotations

import pytest

from privacy_firewall import InMemoryMappingVault, SQLiteMappingVault, create_firewall
from privacy_firewall.resolver import ContextualEntityResolver

CTX = {"tenant_id": "t", "case_id": "c", "thread_id": "one", "actor_id": "a"}
TWO = {**CTX, "thread_id": "two"}
DAY = 86400


@pytest.fixture
def clock(monkeypatch):
    now = [1_000_000.0]
    monkeypatch.setattr("time.time", lambda: now[0])
    return now


@pytest.fixture(params=["memory", "sqlite"])
def vault(request, tmp_path):
    if request.param == "memory":
        return InMemoryMappingVault()
    return SQLiteMappingVault(str(tmp_path / "vault.db"))


def _values(firewall):
    return sorted(v for known in firewall.resolver.memory.values() for v in known.values())


def _send(firewall, text, context=CTX):
    return firewall.anonymize(text=text, context=context).sanitized_text


@pytest.mark.parametrize("trigger", ["anonymize", "rehydrate", "get_mapping"])
def test_expired_value_is_erased_and_its_number_not_reused(clock, vault, trigger):
    firewall = create_firewall(language="en", vault=vault)
    first = _send(firewall, "ana@x.com")
    clock[0] += DAY - 1
    _send(firewall, "nothing here")
    assert _values(firewall) == ["ana@x.com"]

    clock[0] += 1
    if trigger == "anonymize":
        _send(firewall, "nothing here")
    elif trigger == "rehydrate":
        assert firewall.rehydrate(text=first, context=CTX) == first
    else:
        assert firewall.get_mapping(context=CTX) == {}
    assert _values(firewall) == []
    assert not firewall.resolver._uses and not firewall.resolver._origins
    assert not firewall.resolver._expiring
    assert _send(firewall, "bob@x.com") != first


def test_value_lives_while_a_conversation_uses_it(clock, vault):
    firewall = create_firewall(language="en", vault=vault)
    token = _send(firewall, "ana@x.com")
    clock[0] += DAY / 2
    assert _send(firewall, "ana@x.com", TWO) == token
    clock[0] += DAY / 2
    assert _send(firewall, "ana@x.com", TWO) == token
    clock[0] += DAY - 1
    assert firewall.rehydrate(text=token, context=TWO) == "ana@x.com"
    assert _values(firewall) == ["ana@x.com"]
    clock[0] += 1
    firewall.get_mapping(context=TWO)
    assert _values(firewall) == []


def test_values_loaded_after_a_restart_expire_on_time(clock, vault):
    _send(create_firewall(language="en", vault=vault), "ana@x.com")
    clock[0] += DAY - 10
    restarted = create_firewall(language="en", vault=vault)
    _send(restarted, "bob@x.com", TWO)
    assert _values(restarted) == ["ana@x.com", "bob@x.com"]
    clock[0] += 10
    restarted.get_mapping(context=TWO)
    assert _values(restarted) == ["bob@x.com"]


def test_values_of_another_worker_are_not_kept(clock, vault):
    a, b = (create_firewall(language="en", vault=vault) for _ in range(2))
    _send(a, "z@x.com"), _send(b, "z@x.com")
    ana = _send(a, "ana@x.com")
    _send(b, "bob@x.com")
    assert "ana@x.com" not in _values(b)
    assert _send(b, "ana@x.com") == ana
    b.forget(tenant_id="t", case_id="c", thread_id="one")
    assert _values(b) == []


def test_longer_name_is_erased_with_its_conversation(clock):
    resolver = ContextualEntityResolver()
    scope = {"tenant_id": "t", "case_id": "c", "entity_type": "PERSON"}
    token = resolver.resolve_token(**scope, thread_id="1", value="Ana Garcia", ttl_seconds=10)
    assert resolver.resolve_token(**scope, thread_id="2", value="Ana", ttl_seconds=20) == token
    clock[0] += 10
    assert resolver.purge_expired() == 0
    assert list(resolver.memory.values()) == [{token: "ana"}]
    clock[0] += 10
    assert resolver.purge_expired() == 1


def test_expiry_can_be_shortened_extended_or_removed(clock):
    resolver = ContextualEntityResolver()
    scope = {"tenant_id": "t", "case_id": "c", "thread_id": "1", "entity_type": "EMAIL"}
    for value, ttls in {"short": (100, 5), "long": (5, 100), "forever": (5, None)}.items():
        for ttl in ttls:
            resolver.resolve_token(**scope, value=value, ttl_seconds=ttl)
    known = resolver.memory[("t", "tenant:*", "EMAIL")]
    clock[0] += 5
    resolver.purge_expired()
    assert sorted(known.values()) == ["forever", "long"]
    clock[0] += 95
    resolver.purge_expired()
    assert sorted(known.values()) == ["forever"]
