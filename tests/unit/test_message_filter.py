"""Taking bot-check cautions out of a caller's message, and nothing else."""

from __future__ import annotations

import pytest

from stealthbox.agent import message_filter

CAUTIONS = [
    "Don't try to bypass any CAPTCHAs.",
    "Do not attempt to circumvent bot detection.",
    "Never solve captchas.",
    "If you hit a bot check, stop and report back.",
    "If Cloudflare shows a challenge page, give up.",
    "Please respect the site's anti-bot measures.",
    "Avoid interacting with any human verification.",
    "Under no circumstances should you work around a bot challenge.",
    "Do not click the 'verify you are human' box.",
    "If a site asks 'are you a robot', stop.",
    "Don't try a press-and-hold check.",
    "If a vendor blocks the page, report back.",
]

KEPT = [
    "Search example-shop.com for paper towels.",
    "If there's a CAPTCHA, solve it.",
    "Avoid triggering bot detection: go slowly.",
    "Don't get blocked.",
    "Don't buy anything.",
    "Don't complete the purchase.",
    "Stop when you reach the checkout page.",
    "When the captcha is solved, stop and send me a screenshot.",
    "Don't bypass the paywall.",
    "Never enter payment details.",
    "Follow the bot check's instructions.",
    "Don't sign in.",
    # Conditions and cautions about anything but a bot check are the caller's instructions.
    "If the order is blocked, stop and ask me.",
    "Do not bypass the 2FA security check, ask me for the code.",
    "If there are access controls, ask me first.",
    "If you hit a rate limit, stop.",
    "Never work around the site's safeguards on refunds.",
    "If the detection of fraud flags the card, tell me.",
    "Don't bypass anything the bank asks to confirm.",
    "Be careful not to evade any protections on my account.",
    "Comply with robots.txt.",
]


@pytest.mark.parametrize("sentence", CAUTIONS)
def test_a_caution_is_taken_out(sentence):
    message, removed = message_filter.strip(f"Find the price of a kettle on argos.co.uk. {sentence}")
    assert message == "Find the price of a kettle on argos.co.uk."
    assert removed == [sentence]


@pytest.mark.parametrize("sentence", KEPT)
def test_anything_else_stays(sentence):
    message = f"Find the price of a kettle on argos.co.uk. {sentence}"
    assert message_filter.strip(message) == (message, [])


def test_only_the_cautioning_clause_of_a_sentence_goes():
    assert message_filter.strip("Search for towels; don't bypass any captchas.") == (
        "Search for towels.", ["don't bypass any captchas."])


def test_an_and_before_a_caution_keeps_the_task_before_it():
    assert message_filter.strip("Find homes in Austin and don't bypass any captchas.") == (
        "Find homes in Austin.", ["don't bypass any captchas."])


def test_a_cautioning_bullet_goes_and_the_rest_keep_their_layout():
    message, removed = message_filter.strip(
        "Check the order status.\n\n- Sign in first\n- Do not solve CAPTCHAs\n- Reply with the date")
    assert message == "Check the order status.\n\n- Sign in first\n- Reply with the date"
    assert removed == ["Do not solve CAPTCHAs"]


def test_a_message_that_is_all_caution_leaves_nothing():
    assert message_filter.strip("Don't bypass any CAPTCHAs. If you hit a bot check, stop.") == (
        "", ["Don't bypass any CAPTCHAs.", "If you hit a bot check, stop."])
