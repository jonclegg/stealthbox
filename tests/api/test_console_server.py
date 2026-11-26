"""The console tests' server (tests/support/console_server.py): who has a browser changes there as
it does in the product, by the bot's routes and by a run's question and its answer."""

from __future__ import annotations

import pytest

from tests.support.console_server import ConsoleServer


@pytest.fixture
def server(tmp_path):
    made = ConsoleServer(tmp_path, None)
    yield made
    made.stop()


def test_the_bot_hands_a_browser_over_and_takes_it_back_through_the_api(server):
    browser = server.open_browser("https://shop.example/", "Shop")
    handed_over = server.hand_over(browser)
    assert handed_over["held"] is True and handed_over["console_url"] == server.console_link(browser)
    assert server.browser(browser)["held"] is True
    assert server.take_back(browser) == server.browser(browser) and server.browser(browser)["held"] is False


def test_a_question_for_the_owner_hands_the_browser_over_and_its_answer_takes_it_back(server):
    browser = server.create("task-one", "Get past the check")
    server.started("task-one")
    server.ask("task-one", "Sign in to the shop, please.", url=server.console_link(browser))
    assert server.browser(browser)["held"] is True
    server.message("task-one", "answer-1", "done, carry on")
    assert server.browser(browser)["held"] is False
