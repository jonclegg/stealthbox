"""The sentence that tells a bot what to do in each state of a task. These are the bot's instructions."""

from __future__ import annotations

from stealthbox.client.result import ClientError
from stealthbox.tasks.log import BROWSER_CLOSED, NO_PAGE

LOCAL_LINK_PREFIX = "http://127.0.0.1"

REMOTE_LINK_NOTE = (
    " The link opens only on the computer running Stealthbox; if the owner is elsewhere run "
    "`stealthbox share` first and do what its `next` says, then `stealthbox task {id}` for a link that works "
    "anywhere.")

# With no console password the console opens on this computer only, and the owner takes a
# browser over in the console.
PASSWORD_FIRST = (
    " With no console password (`console_password_set` false in `stealthbox status`) the console opens only on this "
    "computer: if the owner is elsewhere, run `stealthbox password` and have them choose one first.")

FAILURE_ADVICE = {
    "reported": "Stealthbox itself reported that it could not do this: tell the owner task.result.text, and do not "
                "send the same request again.",
    "stuck": "The pages stopped changing and Stealthbox gave up: reword the request once with more detail, do not "
             "loop, and if it fails again tell the owner.",
    "step_cap": "The task used the most steps one message gets: reword it once as a smaller goal, do not loop, and "
                "if it fails again tell the owner.",
    "cost_cap": "The task reached the most money one message may cost: reword it once as a smaller goal, do not "
                "loop, and if it fails again tell the owner.",
    "model": "The model could not be reached, or its key is wrong or out of credit: have the owner paste a working "
             "OpenRouter key in the console's Settings (Model key), or run `stealthbox key` and give them the link it "
             "prints, then send the message again with {send}.",
    "browser": "The browser stopped answering: send the message again once with {send}, and if it fails again tell "
               "the owner.",
    "interrupted": "A restart cut the run off: send the message again with {send}.",
    "error": "Stealthbox hit a bug: send the message again once with {send}, and if it fails again tell the owner "
             "the task id {id}.",
}


# A help run works in the caller's browser: the browser is Stealthbox's while the task works or
# waits, and the caller's again once it stops.
LEAVE_THE_BROWSER = ("Do not drive your browser {browser} until the task stops, and send it no input: Stealthbox's "
                     "agent is working in its front page.")
BROWSER_HANDED_BACK = ("Your browser {browser} is yours again: carry on in it from where task.result.text says its "
                       "page was left.")
# The task's browser is gone, and a task stays in the browser it started in.
BROWSER_GONE = ("Your browser {browser} is gone, and a task stays in the browser it started in: open a browser with "
                "`stealthbox open` and start a new task in it with `stealthbox chat --browser <id> --task "
                "<new-task-id> --message-id <new-message-id> \"<message>\"`.")
NO_PAGE_OPEN = ("Your browser {browser} has no page open: open one in it and bring it to the front, then send the "
                "message again with {send}.")
# A task from before browsers per bot names none, and takes no message.
OLD_TASK = ("Task {id} is from before browsers per bot and cannot go on: close it with `stealthbox close-task {id}`, "
            "open a browser with `stealthbox open`, and start a new task in it with `stealthbox chat --browser <id> "
            "--task <new-task-id> --message-id <new-message-id> \"<message>\"`.")
BROWSER_MAYBE_GONE = ("Stealthbox has stopped working in your browser {browser}; task.result.text says whether its "
                      "page is still open.")


def send(identifier: str, what: str = "message") -> str:
    """The command that sends a task a message. With an id of the bot's own it is safe to run
    twice: a shell may stop it, and the same id and text again is a repeat."""
    return f'`stealthbox chat --task {identifier} --message-id <new-message-id> "<{what}>"`'


def task_next(task: dict) -> str:
    """One instruction for the task as it stands, after what to do with the caller's browser."""
    state = task["state"]
    if task["browser"] is None and state != "working":
        return OLD_TASK.format(id=task["id"])
    if state == "working":
        return in_browser(task, LEAVE_THE_BROWSER) + working(task)
    if state == "waiting":
        return in_browser(task, LEAVE_THE_BROWSER) + waiting(task)
    if state == "stopped":
        result = task["result"]
        if result is None:
            return stopped(task)
        broken = result["outcome"] == "failed" and result["why"] == "browser"
        if broken and browser_gone(result):
            return BROWSER_GONE.format(browser=task["browser"])
        if broken and NO_PAGE in result["text"]:
            return NO_PAGE_OPEN.format(browser=task["browser"], send=send(task["id"]))
        return in_browser(task, BROWSER_MAYBE_GONE if broken else BROWSER_HANDED_BACK) + stopped(task)
    raise ClientError(f"the Stealthbox API sent a task state this client does not know: {state}")


def browser_gone(result: dict) -> bool:
    """Whether a failed run says its browser had closed: no retry in that browser can mend it."""
    before, after = BROWSER_CLOSED.split("{browser}")
    return result["text"].startswith(before) and after in result["text"]


def in_browser(task: dict, sentence: str) -> str:
    return sentence.format(browser=task["browser"]) + " " if task["browser"] is not None else ""


def working(task: dict) -> str:
    identifier = task["id"]
    if task["paused"]:
        return (f"The owner has taken over the browser in the console and the task carries on when they hand it "
                f"back: run `stealthbox wait {identifier}` to keep waiting.")
    return f"The task is still working: run `stealthbox wait {identifier}` to keep waiting."


def waiting(task: dict) -> str:
    identifier = task["id"]
    question = task["waiting"]
    if question["for"] != "caller":
        raise ClientError(f"the Stealthbox API sent a question for someone this client does not know: "
                          f"{question['for']}")
    if question["url"] is None:
        return (f"Ask the owner the question in task.waiting.text and send their answer with "
                f"{send(identifier, 'answer')}.")
    sentence = (f"The owner must do this in your browser: send them task.waiting.text and task.waiting.url in the "
                f"same message, now; there they take the browser over in the console, do it, and hand it back. When "
                f"they tell you it is done, answer with {send(identifier, 'done, carry on')}.{PASSWORD_FIRST}")
    if question["url"].startswith(LOCAL_LINK_PREFIX):
        sentence += REMOTE_LINK_NOTE.format(id=identifier)
    return sentence


def stopped(task: dict) -> str:
    identifier = task["id"]
    result = task["result"]
    if result is None:
        return f"The task has no message yet: send one with {send(identifier)}."
    if result["outcome"] == "done":
        files = (" The saved files are listed in task.result.files, in the folder task.files_folder on this computer."
                 if result["files"] else "")
        return (f"The answer is in task.result.text.{files} To follow up run {send(identifier)}; when you are "
                f"finished run `stealthbox close-task {identifier}`.")
    if result["outcome"] == "cancelled":
        return (f"The task was stopped before it finished and nothing more will happen: to go on, send a message "
                f"with {send(identifier)}.")
    if result["outcome"] != "failed":
        raise ClientError(f"the Stealthbox API sent a task outcome this client does not know: {result['outcome']}")
    if result["why"] not in FAILURE_ADVICE:
        raise ClientError(f"the Stealthbox API sent a failure reason this client does not know: {result['why']}")
    return FAILURE_ADVICE[result["why"]].format(id=identifier, send=send(identifier))


def link_next(kind: str, url: str, secret_name: str, check_command: str, this_command: str) -> str:
    """What to do with a one-time link: the bot hands it over, and never asks for what it unlocks."""
    sentence = (f"Give the owner this link now and tell them to {kind}; never ask for the {secret_name} in chat, "
                f"and never accept it if the owner offers it there.")
    sentence += f" Then run `{check_command}` to check it was saved."
    if url.startswith(LOCAL_LINK_PREFIX):
        sentence += (f" The link opens only on the computer running Stealthbox; if the owner is elsewhere run "
                     f"`stealthbox share` (it works before there is a console password), then `{this_command}` "
                     f"again, and give the owner the new link, which opens through the share.")
    return sentence


def share_without_password_next(password_url: str, minutes: float) -> str:
    """The console is shared before it has a password: the owner chooses one through the share."""
    return (f"Send the owner {password_url} in your message now and tell them to choose the console password there "
            f"(it works once and lasts {minutes:g} minutes; never ask for the password in chat). When they say it is "
            f"chosen, run `stealthbox share` again for the console's address and send them that.")


def proxies_next(proxies: list[dict]) -> str:
    """What to do with the list of proxies."""
    if not proxies:
        return ("The owner has set up no proxy: a browser leaves from this computer's own connection. Open one "
                "with `stealthbox open`.")
    return ("Open a browser that leaves through one with `stealthbox open --egress <egress>`; without --egress a "
            "browser leaves the way the owner set.")


def opened_next(browser: dict) -> str:
    """What to do with a browser just opened: drive it, and get help in it when stuck."""
    identifier = browser["id"]
    return (f"Connect to it with Patchright: connect_over_cdp(\"{browser['cdp']}\"); send real input to "
            f"{browser['input']} with \"browser\": \"{identifier}\". When you are stuck run "
            f"`stealthbox chat --browser {identifier} --task <your-task-id> --message-id <your-message-id> "
            f"\"<what you need>\"`. When you are done run `stealthbox close {identifier}`.")
