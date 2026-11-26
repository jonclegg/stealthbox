"""The human-readable form of every command, word for word. A change here is a change to what bots read."""

import re

import pytest

from tests.support.fake_pool import browser_for

GOLDEN = {
    ('status',): (
        'Stealthbox 2.0.0.dev0',
        'Ready: yes',
        'Model key: set',
        'Console password: set',
        'Console: http://127.0.0.1:8423/console',
        'Share: not shared (run: stealthbox share)',
    ),
    ('task', 'golden-done'): (
        'Task golden-done',
        'State: stopped (done)',
        'Browser: b_5e26d7146bd0f49c8b40a1',
        'Site: shop.example.com',
        'Cost: $0.0412',
        '',
        'Conversation:',
        '  caller: Find the price of the blue shoes at shop.example.com.',
        '          Say only the price.',
        '',
        'Answer:',
        '  The blue shoes cost $59.',
        '  They are in stock.',
        'Files, in /Users/owner/.stealthbox2/data/tasks/golden-done/files:',
        '  shoes.png',
        '  notes/price.txt',
        '',
        'Next: Your browser b_5e26d7146bd0f49c8b40a1 is yours again: carry on in it from where task.result.text says its page was left. The answer is in task.result.text. The saved files are listed in task.result.files, in the folder task.files_folder on this computer. To follow up run `stealthbox chat --task golden-done --message-id <new-message-id> "<message>"`; when you are finished run `stealthbox close-task golden-done`.',
    ),
    ('task', 'golden-wait'): (
        'Task golden-wait',
        'State: waiting for the caller',
        'Browser: b_3310469cdfeaf7b3d828ed',
        'Site: shop.example.com',
        'Cost: $0.0100',
        '',
        'Conversation:',
        '  caller: Buy the blue shoes.',
        '',
        'Question for the caller:',
        '  Sign in to the shop.',
        'Link: http://127.0.0.1:8423/console#b_3310469cdfeaf7b3d828ed',
        '',
        'Next: Do not drive your browser b_3310469cdfeaf7b3d828ed until the task stops, and send it no input: Stealthbox\'s agent is working in its front page. The owner must do this in your browser, which is handed over to them already: send them task.waiting.text and task.waiting.url in the same message, now; the link opens the console at your browser, where they have its mouse and keyboard. When they tell you it is done, answer with `stealthbox chat --task golden-wait --message-id <new-message-id> "<done, carry on>"`, which takes the browser back. The console cannot be opened without the console password, even on this computer: if `stealthbox status` shows `console_password_set` false, run `stealthbox password` and have the owner choose one first. The link opens only on the computer running Stealthbox; if the owner is elsewhere run `stealthbox share` first and do what its `next` says, then `stealthbox task golden-wait` for a link that works anywhere.',
    ),
    ('task', 'golden-ask'): (
        'Task golden-ask',
        'State: waiting for the caller',
        'Browser: b_bf2dab36aa81941706fc69',
        'Cost: $0.0100',
        '',
        'Conversation:',
        '  caller: Order shoes.',
        '',
        'Question for the caller:',
        '  Which size do you want?',
        '',
        'Next: Do not drive your browser b_bf2dab36aa81941706fc69 until the task stops, and send it no input: Stealthbox\'s agent is working in its front page. Ask the owner the question in task.waiting.text and send their answer with `stealthbox chat --task golden-ask --message-id <new-message-id> "<answer>"`.',
    ),
    ('task', 'golden-fail'): (
        'Task golden-fail',
        'State: stopped (failed, stuck)',
        'Browser: b_7bb57c9346b66af507fc77',
        'Cost: $0.2000',
        '',
        'Conversation:',
        '  caller: Open the vault.',
        '',
        'Failed:',
        '  The page never changed.',
        '',
        'Next: Your browser b_7bb57c9346b66af507fc77 is yours again: carry on in it from where task.result.text says its page was left. The pages stopped changing and Stealthbox gave up: reword the request once with more detail, do not loop, and if it fails again tell the owner.',
    ),
    ('task', 'golden-work'): (
        'Task golden-work',
        'State: working',
        'Browser: b_4c6fe1fc3d8c45a4680e90',
        '',
        'Conversation:',
        '  caller: Look around.',
        '',
        "Next: Do not drive your browser b_4c6fe1fc3d8c45a4680e90 until the task stops, and send it no input: Stealthbox's agent is working in its front page. The task is still working: run `stealthbox wait golden-work` to keep waiting.",
    ),
    ('task', 'golden-multi'): (
        'Task golden-multi',
        'State: waiting for the caller',
        'Browser: b_8e8b494be7798b7b7d681f',
        'Cost: $0.0400',
        '',
        'Conversation:',
        '  caller: Find shoes.',
        '  stealthbox (done): Blue shoes, $59.',
        '  caller: Now the red ones.',
        "  note: Taken out of the caller's message before Stealthbox's agent saw it.",
        '',
        'Question for the caller:',
        '  Which size?',
        '',
        'Next: Do not drive your browser b_8e8b494be7798b7b7d681f until the task stops, and send it no input: Stealthbox\'s agent is working in its front page. Ask the owner the question in task.waiting.text and send their answer with `stealthbox chat --task golden-multi --message-id <new-message-id> "<answer>"`.',
    ),
    ('tasks',): (
        'ID                                    STATE      SITE                  FIRST MESSAGE                                     WHEN',
        'golden-multi                          waiting    -                     Find shoes.                                       2023-11-14 22:17 UTC',
        'golden-work                           working    -                     Look around.                                      2023-11-14 22:16 UTC',
        'golden-fail                           failed     -                     Open the vault.                                   2023-11-14 22:16 UTC',
        'golden-ask                            waiting    -                     Order shoes.                                      2023-11-14 22:15 UTC',
        'golden-wait                           waiting    shop.example.com      Buy the blue shoes.                               2023-11-14 22:14 UTC',
        'golden-done                           done       shop.example.com      Find the price of the blue shoes at shop.exam...  2023-11-14 22:14 UTC',
    ),
    ('browsers',): (
        'ID                        OPENED                HELD  HELPING               PAGE',
        'b_8e8b494be7798b7b7d681f  2023-11-14 22:13 UTC  no    golden-multi          about:blank',
        'b_4c6fe1fc3d8c45a4680e90  2023-11-14 22:13 UTC  no    golden-work           about:blank',
        'b_7bb57c9346b66af507fc77  2023-11-14 22:13 UTC  no    -                     about:blank',
        'b_bf2dab36aa81941706fc69  2023-11-14 22:13 UTC  no    golden-ask            about:blank',
        'b_3310469cdfeaf7b3d828ed  2023-11-14 22:13 UTC  no    golden-wait           about:blank',
        'b_5e26d7146bd0f49c8b40a1  2023-11-14 22:13 UTC  no    -                     about:blank',
    ),
    ('hand-over', 'b_5e26d7146bd0f49c8b40a1'): (
        'Browser b_5e26d7146bd0f49c8b40a1 is handed over to the owner.',
        'Console: http://127.0.0.1:8423/console#b_5e26d7146bd0f49c8b40a1',
        '',
        'Next: Send the owner http://127.0.0.1:8423/console#b_5e26d7146bd0f49c8b40a1 in your message now and say what to do there: the link opens the console at your browser, where they have its mouse and keyboard. Do not drive your browser b_5e26d7146bd0f49c8b40a1 and send it no input (it is refused) until they tell you they are done, then run `stealthbox take-back b_5e26d7146bd0f49c8b40a1`. The console cannot be opened without the console password, even on this computer: if `stealthbox status` shows `console_password_set` false, run `stealthbox password` and have the owner choose one first. The link opens only on the computer running Stealthbox; if the owner is elsewhere run `stealthbox share` first and do what its `next` says, then `stealthbox hand-over b_5e26d7146bd0f49c8b40a1` again for a link that works anywhere.',
    ),
    ('take-back', 'b_5e26d7146bd0f49c8b40a1'): (
        'Browser b_5e26d7146bd0f49c8b40a1 is taken back from the owner.',
        '',
        'Next: Your browser b_5e26d7146bd0f49c8b40a1 is yours again: carry on in it; the box takes your input again.',
    ),
    ('share',): (
        'The console is shared at https://example.trycloudflare.com/console',
        'It asks for the console password, which only the owner knows. Stop sharing with: stealthbox unshare',
        'Next: Send the owner https://example.trycloudflare.com/console in your message now; the console asks for the console password, which only the owner knows. Stop sharing with `stealthbox unshare` when they ask.',
    ),
    ('key',): (
        'Give the owner this link: http://127.0.0.1:8423/link/code1',
        'It works once and lasts 15 minutes. Never ask for the model key in chat.',
        'Next: Give the owner this link now and tell them to paste the model key into it; never ask for the model key in chat, and never accept it if the owner offers it there. Then run `stealthbox status` to check it was saved. The link opens only on the computer running Stealthbox; if the owner is elsewhere run `stealthbox share` (it works before there is a console password), then `stealthbox key` again, and give the owner the new link, which opens through the share.',
    ),
    ('password',): (
        'Give the owner this link: http://127.0.0.1:8423/link/code1',
        'It works once and lasts 15 minutes. Never ask for the console password in chat.',
        'Next: Give the owner this link now and tell them to choose the console password there; never ask for the console password in chat, and never accept it if the owner offers it there. Then run `stealthbox status` to check it was saved. The link opens only on the computer running Stealthbox; if the owner is elsewhere run `stealthbox share` (it works before there is a console password), then `stealthbox password` again, and give the owner the new link, which opens through the share.',
    ),
    ('smoke', 'example.com'): (
        'Reached 1 of 1 sites.',
        '  reached example.com  screenshot: /Users/owner/.stealthbox2/data/smoke/1/example.com.jpg',
        'Next: Show the owner the screenshots listed in results[].screenshot.',
    ),
    ('unshare',): (
        'Stopped sharing. The old link no longer works.',
    ),
    ('help',): (
        'Usage: stealthbox <command> [--json]',
        '',
        'Commands:',
        '  status      Is Stealthbox ready, what is set up, where the console is.',
        '  open        Open a browser of your own (on the way out --site needs) and print its id and CDP address.',
        '  browsers    List the open browsers: id, address, whether the owner has it, the task helping in it.',
        '  hand-over   Hand your browser to the owner and print the console link to send them; your input is refused until you take it back.',
        '  take-back   Take your browser back once the owner is done: it takes your input again.',
        '  close       Close your browser when you are done; its sign-ins are kept.',
        "  chat        Get unstuck: start a task that works in the front page of your --browser (under --task's id when it is new; a new task needs --browser), or send a message to one, wait up to --wait seconds (default 75) and print the task.",
        '  wait        Keep waiting (default 75 seconds) for a task to stop or ask, and print it.',
        '  task        Show one task: state, conversation, result or question, files, cost.',
        '  tasks       List the tasks: id, state, site, first message, when.',
        '  stop-task   Stop the run in progress.',
        '  close-task  Close a task: it leaves the list.',
        '  share       Start the console link for other devices and print it; with no console password yet, a link through it to choose one.',
        '  unshare     Stop the console link for other devices.',
        '  key         Print a one-time link for the owner to set the model key.',
        '  password    Print a one-time link for the owner to set the console password.',
        '  smoke       Visit the sites, wait (default 75 seconds) and print which were reached and the screenshots.',
        '  help        Print usage; `help --json` prints the command list as JSON.',
        '',
        'Run on the host, not here: start, stop, update.',
        'Every command takes --json: it then prints exactly one JSON object on stdout.',
        'Exit codes: 0 it did what was asked (a task that is done, cancelled, waiting or still working is 0), 1 it failed, 2 wrong usage, 3 this computer needs a container engine (from the launcher), 4 the owner must do something first.',
        'Run `stealthbox <command> --help` for one command.',
    ),
    ('chat', '--help'): (
        'Usage: stealthbox chat "<message>" [--browser <id>] [--task <id>] [--message-id <id>] [--wait <seconds>] [--json]',
        '',
        "Get unstuck: start a task that works in the front page of your --browser (under --task's id when it is new; a new task needs --browser), or send a message to one, wait up to --wait seconds (default 75) and print the task.",
    ),
}


def message(text):
    return ("message", "caller", {"id": "m", "text": text})


@pytest.fixture(autouse=True)
def tasks(api):
    api.seed("golden-done", message("Find the price of the blue shoes at shop.example.com.\nSay only the price."),
             ("started", "stealthbox", {"message": 2}),
             ("result", "stealthbox", {"message": 2, "outcome": "done", "why": None,
                                       "text": "The blue shoes cost $59.\nThey are in stock.",
                                       "files": ["shoes.png", "notes/price.txt"], "cost_usd": 0.0412,
                                       "site": "shop.example.com"}))
    api.seed("golden-wait", message("Buy the blue shoes."), ("started", "stealthbox", {"message": 2}),
             ("question", "stealthbox", {"message": 2, "for": "caller", "text": "Sign in to the shop.",
                                         "url": f"http://127.0.0.1:8423/console#{browser_for('browser-2')}",
                                         "cost_usd": 0.01, "site": "shop.example.com"}))
    api.seed("golden-ask", message("Order shoes."), ("started", "stealthbox", {"message": 2}),
             ("question", "stealthbox", {"message": 2, "for": "caller", "text": "Which size do you want?",
                                         "url": None, "cost_usd": 0.01}))
    api.seed("golden-fail", message("Open the vault."), ("started", "stealthbox", {"message": 2}),
             ("result", "stealthbox", {"message": 2, "outcome": "failed", "why": "stuck",
                                       "text": "The page never changed.", "files": [], "cost_usd": 0.2}))
    api.seed("golden-work", message("Look around."), ("started", "stealthbox", {"message": 2}))
    api.seed("golden-multi", message("Find shoes."), ("started", "stealthbox", {"message": 2}),
             ("result", "stealthbox", {"message": 2, "outcome": "done", "why": None, "text": "Blue shoes, $59.",
                                       "files": [], "cost_usd": 0.03}),
             message("Now the red ones."), ("started", "stealthbox", {"message": 5}),
             ("note", "system", {"text": "Taken out of the caller's message before Stealthbox's agent saw it."}),
             ("question", "stealthbox", {"message": 5, "for": "caller", "text": "Which size?", "url": None,
                                         "cost_usd": 0.01}))


def as_written(text, api):
    """The text with what differs from one run to the next put back: this run's port and a link's one-time code."""
    return re.sub(r"/link/[A-Za-z0-9_-]+", "/link/code1", text.replace(f"127.0.0.1:{api.port}", "127.0.0.1:8423"))


@pytest.mark.parametrize("arguments", GOLDEN)
def test_the_text_is_word_for_word(run, api, arguments):
    result = run(*arguments)
    assert as_written(result.out, api) == "\n".join(GOLDEN[arguments]) + "\n"
    assert result.err == ""
    assert result.code == (1 if arguments == ("task", "golden-fail") else 0)
