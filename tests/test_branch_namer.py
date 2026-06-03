import pytest
from src.git.branch_namer import make_branch_name


def test_normal_title() -> None:
    name = make_branch_name("4821", "Login screen crashes on biometric auth")
    assert name == "bugfix/BUG-4821-login-screen-crashes-on-biometric-auth"


def test_special_chars_stripped() -> None:
    name = make_branch_name("100", "Fix: [URGENT] payment form (null pointer)!")
    assert "/" not in name.split("BUG-100-", 1)[1]
    assert "(" not in name
    assert "!" not in name
    assert name.startswith("bugfix/BUG-100-")


def test_non_ascii_transliterated() -> None:
    name = make_branch_name("200", "Fehler beim Einloggen: Passwort falsch")
    assert name.isascii()
    assert name.startswith("bugfix/BUG-200-")


def test_very_long_title_truncated() -> None:
    long_title = "a " * 60
    name = make_branch_name("300", long_title)
    slug = name.split("BUG-300-", 1)[1]
    assert len(slug) <= 50


def test_empty_title_uses_fallback() -> None:
    name = make_branch_name("400", "")
    assert name == "bugfix/BUG-400-fix"


def test_duplicate_branch_appends_version() -> None:
    existing = ["bugfix/BUG-500-duplicate-title"]
    name = make_branch_name("500", "Duplicate title", existing_branches=existing)
    assert name == "bugfix/BUG-500-duplicate-title-v2"


def test_duplicate_branch_increments_further() -> None:
    existing = ["bugfix/BUG-600-something", "bugfix/BUG-600-something-v2"]
    name = make_branch_name("600", "something", existing_branches=existing)
    assert name == "bugfix/BUG-600-something-v3"


def test_no_consecutive_hyphens() -> None:
    name = make_branch_name("700", "Fix --- multiple --- hyphens")
    slug = name.split("BUG-700-", 1)[1]
    assert "--" not in slug


def test_lowercase_output() -> None:
    name = make_branch_name("800", "UPPERCASE TITLE WITH CAPS")
    assert name == name.lower()
