"""Saved logins, encrypted at rest, private to the owner."""

from __future__ import annotations

import string
import threading

import pytest

from stealthbox.data import Data
from stealthbox.logins import LoginSaved, Logins, LoginsError, strong_password

USERNAME = "owner@example.com"
PASSWORD = "correct horse battery staple 42"


@pytest.fixture
def logins(tmp_path):
    return Logins(Data(tmp_path))


def test_a_saved_login_comes_back_and_is_not_on_disk_in_the_clear(logins):
    logins.save("example.com", USERNAME, PASSWORD)
    assert logins.get("example.com") == (USERNAME, PASSWORD)
    blob = logins.path.read_bytes()
    assert PASSWORD.encode() not in blob and USERNAME.encode() not in blob
    assert logins.get("other.example") is None


def test_the_file_and_its_key_are_the_owners_alone(logins):
    logins.save("example.com", USERNAME, PASSWORD)
    assert logins.path.stat().st_mode & 0o777 == 0o600
    assert logins.key_path.stat().st_mode & 0o777 == 0o600
    assert len(logins.key_path.read_bytes()) == 32


def test_the_file_without_its_key_cannot_be_read(logins, tmp_path):
    logins.save("example.com", USERNAME, PASSWORD)
    other = Data(tmp_path / "copy")
    other.logins.write_bytes(logins.path.read_bytes())
    with pytest.raises(Exception):  # noqa: B017 - cryptography's InvalidTag
        Logins(other).get("example.com")


def test_a_key_of_the_wrong_size_is_refused(logins):
    logins.key_path.write_bytes(b"short")
    with pytest.raises(LoginsError, match="32-byte key"):
        logins.save("example.com", USERNAME, PASSWORD)


def test_a_login_is_found_by_the_site_a_page_is_on(logins):
    logins.save("costco.com", USERNAME, PASSWORD)
    logins.save("accounts.costco.com", "other@example.com", PASSWORD)
    assert logins.site_for("https://www.costco.com/ap/signin") == "costco.com"
    assert logins.site_for("https://accounts.costco.com/login") == "accounts.costco.com"
    assert logins.site_for("https://costco.com.evil.example/") is None
    assert logins.site_for("https://notcostco.com/") is None
    assert logins.site_for("about:blank") is None


def test_a_new_password_never_replaces_a_login_saved_for_another_account(logins):
    first, made = logins.new_password("tiktok.com", "tiktok@signup.example")
    assert made and logins.new_password("tiktok.com", "tiktok@signup.example") == (first, False)
    with pytest.raises(LoginSaved, match="another account on tiktok.com"):
        logins.new_password("tiktok.com", "tiktok2@signup.example")
    logins.save("example.com", USERNAME, PASSWORD)
    with pytest.raises(LoginSaved):
        logins.new_password("example.com", "new@signup.example")
    assert logins.get("tiktok.com") == ("tiktok@signup.example", first)
    assert logins.get("example.com") == (USERNAME, PASSWORD)


def test_saving_another_username_keeps_the_replaced_one(logins):
    logins.save("example.com", USERNAME, PASSWORD)
    logins.save("example.com", "second@example.com", "another")
    logins.save("example.com", "second@example.com", "changed")
    assert [login["username"] for login in logins._read()["example.com"]["previous"]] == [USERNAME]


def test_the_list_never_holds_a_password_and_forget_removes(tmp_path):
    logins = Logins(Data(tmp_path), clock=lambda: 1_700_000_000.0)
    logins.save("example.com", USERNAME, PASSWORD)
    [listed] = logins.list()
    assert listed == {"site": "example.com", "username": USERNAME, "when": 1_700_000_000.0}
    assert logins.forget("example.com") and not logins.forget("example.com")
    assert logins.get("example.com") is None


def test_two_sign_ups_at_once_get_one_password(logins):
    passwords = []
    threads = [threading.Thread(target=lambda: passwords.append(logins.new_password("x.example", "a@b.example")[0]))
               for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(set(passwords)) == 1


def test_generated_passwords_are_strong_and_use_only_widely_accepted_symbols():
    for _ in range(300):
        password = strong_password()
        assert len(password) == 16 and set(password) <= set(string.ascii_letters + string.digits + "!#$%?@")
        for group in (string.ascii_lowercase, string.ascii_uppercase, string.digits, "!#$%?@"):
            assert any(character in group for character in password)
