"""Tests for anonymous browser session identity."""

import re

import pytest

from web.guest_session import (
    SESSION_ID_KEY,
    get_or_create_guest_session,
    validate_guest_session_id,
)


def test_guest_identity_generated():
    state = {}

    identity = get_or_create_guest_session(state)

    assert re.fullmatch(r"[0-9a-f]{64}", identity)
    assert state[SESSION_ID_KEY] == identity


def test_guest_identity_preserved():
    state = {}

    first = get_or_create_guest_session(state)
    second = get_or_create_guest_session(state)

    assert first == second


def test_independent_sessions_have_distinct_identities():
    first = get_or_create_guest_session({})
    second = get_or_create_guest_session({})

    assert first != second


def test_existing_valid_identity_preserved():
    identity = "a" * 64
    state = {SESSION_ID_KEY: identity}

    assert get_or_create_guest_session(state) == identity


def test_unrelated_session_state_preserved():
    state = {"carrier": "northbridge_express"}

    get_or_create_guest_session(state)

    assert state["carrier"] == "northbridge_express"


def test_secure_random_generator_used(monkeypatch):
    calls = []

    def generate_token(size):
        calls.append(size)
        return "b" * 64

    monkeypatch.setattr(
        "web.guest_session.secrets.token_hex",
        generate_token,
    )

    assert get_or_create_guest_session({}) == "b" * 64
    assert calls == [32]


def test_existing_identity_does_not_generate_new_token(monkeypatch):
    def unexpected_generation(size):
        pytest.fail("Existing identity must not be regenerated.")

    monkeypatch.setattr(
        "web.guest_session.secrets.token_hex",
        unexpected_generation,
    )

    state = {SESSION_ID_KEY: "a" * 64}

    assert get_or_create_guest_session(state) == "a" * 64


@pytest.mark.parametrize(
    "identity",
    [
        "",
        "a" * 63,
        "a" * 65,
        "g" * 64,
        "A" * 64,
        "../" + "a" * 61,
        "a" * 64 + "\n",
    ],
)
def test_malformed_identity_rejected(identity):
    with pytest.raises(ValueError, match="Invalid guest"):
        validate_guest_session_id(identity)


@pytest.mark.parametrize(
    "identity",
    [None, 123, True, [], {}],
)
def test_non_string_identity_rejected(identity):
    with pytest.raises(TypeError, match="must be a string"):
        validate_guest_session_id(identity)


def test_invalid_existing_identity_not_silently_replaced():
    state = {SESSION_ID_KEY: "invalid"}

    with pytest.raises(ValueError):
        get_or_create_guest_session(state)

    assert state[SESSION_ID_KEY] == "invalid"


def test_invalid_generated_identity_not_stored(monkeypatch):
    monkeypatch.setattr(
        "web.guest_session.secrets.token_hex",
        lambda size: "invalid",
    )

    state = {}

    with pytest.raises(ValueError):
        get_or_create_guest_session(state)

    assert SESSION_ID_KEY not in state
