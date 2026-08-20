"""Unit tests for the shared primitives: passwords, ids, crypto, diff, time."""

from datetime import UTC

import pytest

from src.config.diff import diff_payloads, matches_any, protected_paths_in
from src.core.crypto import decrypt, encrypt, mask_secret
from src.core.id_generator import ALPHABET, new_order_code, random_code
from src.core.password import hash_password, verify_password
from src.core.security import verify_hmac_sha256
from src.core.time_utils import local_date, to_display, utc_now


def test_password_round_trip():
    stored = hash_password("correct horse battery staple")

    assert verify_password("correct horse battery staple", stored) is True
    assert verify_password("wrong", stored) is False


def test_unknown_user_still_returns_false_not_an_error():
    """The dummy-hash path must behave like a failed verification, not blow up."""
    assert verify_password("anything", None) is False


def test_order_code_uses_the_safe_alphabet():
    code = new_order_code("DH-", 10)

    assert code.startswith("DH-")
    body = code.removeprefix("DH-")
    assert len(body) == 10
    assert set(body) <= set(ALPHABET)
    # Characters that are easy to misread over the phone must be absent.
    assert not set("ILOU") & set(ALPHABET)


def test_order_codes_do_not_collide_in_bulk():
    codes = {random_code(10) for _ in range(10_000)}
    assert len(codes) == 10_000


def test_crypto_round_trip_and_key_version():
    token, version = encrypt("page-access-token")

    assert decrypt(token) == "page-access-token"
    # Two keys are configured for tests, newest first, so version == ring length.
    assert version == 2


def test_decrypt_rejects_garbage():
    with pytest.raises(ValueError):
        decrypt(b"not-a-fernet-token")


def test_mask_secret_keeps_only_the_tail():
    assert mask_secret("1234567890") == "••••••7890"
    assert mask_secret("abc") == "•••"
    assert mask_secret(None) == ""


def test_diff_reports_only_changed_leaves():
    changes = diff_payloads(
        {"llm": {"model": "a", "temperature": 0.3}},
        {"llm": {"model": "b", "temperature": 0.3}},
    )

    assert changes == [{"path": "llm.model", "old": "a", "new": "b"}]


def test_diff_treats_a_list_as_one_value():
    changes = diff_payloads(
        {"persona": {"hard_rules": ["a", "b"]}}, {"persona": {"hard_rules": ["b", "a"]}}
    )

    assert [c["path"] for c in changes] == ["persona.hard_rules"]


def test_protected_path_matching_handles_wildcards():
    patterns = {"payment.*", "llm.model"}

    assert matches_any("payment.account_number", patterns) is True
    assert matches_any("llm.model", patterns) is True
    assert matches_any("llm.temperature", patterns) is False

    changes = [{"path": "payment.bank_code"}, {"path": "rag.top_k"}]
    assert protected_paths_in(changes, patterns) == ["payment.bank_code"]


def test_utc_now_is_timezone_aware():
    moment = utc_now()

    assert moment.tzinfo is not None
    assert moment.utcoffset().total_seconds() == 0


def test_display_conversion_uses_the_configured_zone():
    moment = utc_now().replace(tzinfo=UTC)

    converted = to_display(moment, "Asia/Ho_Chi_Minh")

    assert converted.utcoffset().total_seconds() == 7 * 3600
    assert local_date(moment, "Asia/Ho_Chi_Minh") == converted.date()


def test_bad_timezone_falls_back_instead_of_raising():
    moment = utc_now()
    assert to_display(moment, "Not/AZone").utcoffset().total_seconds() == 7 * 3600


def test_hmac_signature_verification():
    secret = "app-secret"
    body = b'{"entry":[]}'
    import hashlib
    import hmac

    good = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    assert verify_hmac_sha256(secret, body, good) is True
    assert verify_hmac_sha256(secret, body, "sha256=deadbeef") is False
    assert verify_hmac_sha256("", body, good) is False
