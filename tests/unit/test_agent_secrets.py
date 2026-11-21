"""Which usernames a person gave: a new account's password is made only for one of them."""

from __future__ import annotations

import pytest

from stealthbox.agent.secrets import named_in
from stealthbox.config import Config

FLIGHT = "Book a flight to Denver on united.com for a week"


@pytest.mark.parametrize("username", ["united", "den", "a", "Denver.", "on", "com", "united.co"])
def test_a_part_of_a_word_or_a_short_word_is_not_a_username_given(username):
    assert not named_in([FLIGHT], username, shortest=Config.username_min_length)


@pytest.mark.parametrize("message, username", [
    ("Sign up with shop@signup.example.", "shop@signup.example"),
    ("Make an account as amy_2, then tell me", "amy_2"),
    ("use the name Amy-Lee (not Amy)", "amy-lee"),
    ("Sign up for the shop: shop+news@signup.example", "shop+news@signup.example"),
    (FLIGHT, "united.com"),
])
def test_a_whole_token_of_three_or_more_characters_is(message, username):
    assert named_in(["Check my orders", message], username, shortest=Config.username_min_length)


def test_the_shortest_username_given_is_the_configs():
    assert Config.username_min_length == 3
    assert named_in(["Sign up as jo"], "jo", shortest=2)
    assert not named_in(["Sign up as jo"], "jo", shortest=Config.username_min_length)
