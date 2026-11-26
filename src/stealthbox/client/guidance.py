"""The sentence that tells a bot what to do in each state of a task. These are the bot's instructions."""

from __future__ import annotations

from stealthbox.client.result import ClientError
from stealthbox.tasks.log import BROWSER_CLOSED, NO_PAGE, NOT_HANDED_OVER, NOT_TAKEN_BACK

LOCAL_LINK_PREFIX = "http://127.0.0.1"

REMOTE_LINK_NOTE = (
    " The link opens only on the computer running Stealthbox; if the owner is elsewhere run "
    "`stealthbox share` first and do what its `next` says, then `stealthbox task {id}` for a link that works "
    "anywhere.")

# Nobody can sign in to the console without a password, on this computer as anywhere, and the owner
# works in a browser handed over to them in the console.
PASSWORD_FIRST = (
    " The console cannot be opened without the console password, even on this computer: if `stealthbox status` "
    "shows `console_password_set` false, run `stealthbox password` and have the owner choose one first.")

FAILURE_ADVICE = {
    "reported": "Stealthbox itself reported that it could not do this: tell the owner task.result.text, and do not "
                "send the same request again.",
    "stuck": "The pages stopped changing and Stealthbox gave up: reword the request once with more detail, do not "
             "loop, and if it fails again tell the owner.",
    "step_cap": "The task used the most steps one message gets: reword it once as a smaller goal, do not loop, and "
                "if it fails again tell the owner.",
    "cost_cap": "The task reached the most money one message may cost: reword it once as a smaller goal, do not "
                "loop, and if it fails again tell the owner.",
    "model": "The model could not be reached, or its key is wrong or out of credit: run `stealthbox key`, give the "
             "owner the link it prints, then send the message again with {send}.",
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
# The box refused to change who has the browser, so the run did not go on, or did not ask.
NOT_TAKEN_BACK_NEXT = ("Stealthbox could not take your browser {browser} back from the owner, so nothing was done: "
                       "run `stealthbox take-back {browser}`, then send the message again with {send}.")
NOT_HANDED_OVER_NEXT = ("Stealthbox could not hand your browser {browser} over to the owner, so the step for them in "
                        "task.result.text was not asked: run `stealthbox hand-over {browser}` and do what its `next` "
                        "says; once the owner is done and you have taken the browser back, send the message again "
                        "with {send}.")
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
        if broken and starts_as(result["text"], NOT_TAKEN_BACK, "browser"):
            return NOT_TAKEN_BACK_NEXT.format(browser=task["browser"], send=send(task["id"]))
        if broken and starts_as(result["text"], NOT_HANDED_OVER, "question"):
            return NOT_HANDED_OVER_NEXT.format(browser=task["browser"], send=send(task["id"]))
        return in_browser(task, BROWSER_MAYBE_GONE if broken else BROWSER_HANDED_BACK) + stopped(task)
    raise ClientError(f"the Stealthbox API sent a task state this client does not know: {state}")


def browser_gone(result: dict) -> bool:
    """Whether a failed run says its browser had closed: no retry in that browser can mend it."""
    before, after = BROWSER_CLOSED.split("{browser}")
    return result["text"].startswith(before) and after in result["text"]


def starts_as(text: str, template: str, field: str) -> bool:
    """Whether `text` begins as `template` does, up to its first `{field}`."""
    return text.startswith(template.split("{" + field + "}")[0])


def in_browser(task: dict, sentence: str) -> str:
    return sentence.format(browser=task["browser"]) + " " if task["browser"] is not None else ""


def working(task: dict) -> str:
    identifier = task["id"]
    if task["paused"] and task["browser_held"]:
        return (f"The browser is handed over to the owner, so the task is held: once the owner is done run "
                f"`stealthbox take-back {task['browser']}`, and the task carries on; then run `stealthbox wait "
                f"{identifier}`.")
    if task["paused"]:
        return (f"The task is paused (POST /v1/tasks/{identifier}/pause): Stealthbox's agent holds until whoever "
                f"paused it resumes it (POST /v1/tasks/{identifier}/resume). If you did not pause it, tell the owner; "
                f"run `stealthbox wait {identifier}` to keep waiting.")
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
    if task["browser_held"]:
        sentence = (f"The owner must do this in your browser, which is handed over to them already: send them "
                    f"task.waiting.text and task.waiting.url in the same message, now; the link opens the console at "
                    f"your browser, where they have its mouse and keyboard.")
    else:
        sentence = (f"The owner must do this in your browser, which you have taken back since, so the console shows "
                    f"it view only: run `stealthbox hand-over {task['browser']}` first, then send the owner "
                    f"task.waiting.text and task.waiting.url in the same message, now; the link opens the console at "
                    f"your browser, where they then have its mouse and keyboard.")
    sentence += (f" When they tell you it is done, answer with {send(identifier, 'done, carry on')}, which takes the "
                 f"browser back.{PASSWORD_FIRST}")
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


def handed_over_next(browser: dict, console_url: str) -> str:
    """What to do with a browser just handed over: the owner gets the link, the bot keeps off
    until they are done, then takes it back."""
    identifier = browser["id"]
    sentence = (f"Send the owner {console_url} in your message now and say what to do there: the link opens the "
                f"console at your browser, where they have its mouse and keyboard. Do not drive your browser "
                f"{identifier} and send it no input (it is refused) until they tell you they are done, then run "
                f"`stealthbox take-back {identifier}`.{PASSWORD_FIRST}")
    if console_url.startswith(LOCAL_LINK_PREFIX):
        sentence += (f" The link opens only on the computer running Stealthbox; if the owner is elsewhere run "
                     f"`stealthbox share` first and do what its `next` says, then `stealthbox hand-over {identifier}` "
                     f"again for a link that works anywhere.")
    return sentence


def taken_back_next(browser: dict) -> str:
    """What to do with a browser just taken back: it is the bot's, and a help run it held goes on."""
    identifier = browser["id"]
    if browser["helping"] is not None:
        return (f"Your browser {identifier} is no longer the owner's, and task {browser['helping']} is in it: run "
                f"`stealthbox task {browser['helping']}` and do what its `next` says.")
    return f"Your browser {identifier} is yours again: carry on in it; the box takes your input again."


def opened_next(browser: dict) -> str:
    """What to do with a browser just opened: drive it, and get help in it when stuck."""
    identifier = browser["id"]
    return (f"Connect to it with Patchright: connect_over_cdp(\"{browser['cdp']}\"); send real input to "
            f"{browser['input']} with \"browser\": \"{identifier}\". When you are stuck run "
            f"`stealthbox chat --browser {identifier} --task <your-task-id> --message-id <your-message-id> "
            f"\"<what you need>\"`. When you are done run `stealthbox close {identifier}`.")
