"""The sentence that tells a bot what to do in each state of a task. These are the bot's instructions."""

from __future__ import annotations

from stealthbox.client.result import ClientError

LOCAL_LINK_PREFIX = "http://127.0.0.1"

REMOTE_LINK_NOTE = (
    " The link opens only on the computer running Stealthbox; if the owner is elsewhere run "
    "`stealthbox share` first and do what its `next` says, then `stealthbox task {id}` for a link that works "
    "anywhere.")

# Nobody can sign in to the console without a password, on this computer as anywhere, and the
# owner does a handed-off step in the console's live browser.
PASSWORD_FIRST = (
    " The console cannot be opened without the console password, even on this computer: if `stealthbox status` "
    "shows `console_password_set` false, run `stealthbox password` and have the owner choose one first.")

# A saved-login link in a question is good for `link_seconds`, and the question stays open longer.
FRESH_LOGIN_LINK = (
    " The save-login link in the text expires after 15 minutes: if it has, run `stealthbox login-link {site}` "
    "for a new one and send that.")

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


# A task in the caller's own tab of the main browser: the tab is Stealthbox's while the task
# works or waits, and the caller's again once it stops.
LEAVE_THE_TAB = ("Do not touch your tab {tab} until the task stops, and send no input to any tab of the main browser "
                 "meanwhile: Stealthbox's agent is working in it, and input goes to whichever tab is in front.")
TAB_HANDED_BACK = "Your tab {tab} is yours again: carry on in it from where task.result.text says it was left."
TAB_MAYBE_GONE = "Stealthbox has stopped working in your tab {tab}; task.result.text says whether it is still open."


def send(identifier: str, what: str = "message") -> str:
    """The command that sends a task a message. With an id of the bot's own it is safe to run
    twice: a shell may stop it, and the same id and text again is a repeat."""
    return f'`stealthbox chat --task {identifier} --message-id <new-message-id> "<{what}>"`'


def task_next(task: dict) -> str:
    """One instruction for the task as it stands; for a task in the caller's own tab, what to
    do with the tab first."""
    state = task["state"]
    if state == "working":
        return in_tab(task, LEAVE_THE_TAB) + working(task)
    if state == "waiting":
        return in_tab(task, LEAVE_THE_TAB) + waiting(task)
    if state == "stopped":
        result = task["result"]
        if result is None:
            return stopped(task)
        broken = result["outcome"] == "failed" and result["why"] == "browser"
        return in_tab(task, TAB_MAYBE_GONE if broken else TAB_HANDED_BACK) + stopped(task)
    raise ClientError(f"the Stealthbox API sent a task state this client does not know: {state}")


def in_tab(task: dict, sentence: str) -> str:
    return sentence.format(tab=task["tab"]) + " " if task["tab"] is not None else ""


def working(task: dict) -> str:
    identifier = task["id"]
    if task["paused"]:
        return (f"The owner has taken over the browser in the console and the task carries on when they hand it "
                f"back: run `stealthbox wait {identifier}` to keep waiting.")
    return f"The task is still working: run `stealthbox wait {identifier}` to keep waiting."


def waiting(task: dict) -> str:
    identifier = task["id"]
    question = task["waiting"]
    if question["for"] == "caller":
        return (f"Ask the owner the question in task.waiting.text and send their answer with "
                f"{send(identifier, 'answer')}.")
    if question["for"] != "user":
        raise ClientError(f"the Stealthbox API sent a question for someone this client does not know: "
                          f"{question['for']}")
    fresh = ""
    text = question["text"].lower()
    if "login" in text and "save" in text:
        fresh = FRESH_LOGIN_LINK.format(site=task["site"] or "<site>")
    carry_on = (f"when they tell you it is done, send {send(identifier, 'Done, carry on')} and then run "
                f"`stealthbox wait {identifier}`.")
    if question["url"] is None:
        return f"Send the owner task.waiting.text now; {carry_on}{fresh}{PASSWORD_FIRST}"
    sentence = (f"Send the owner task.waiting.text and task.waiting.url in the same message, now: the link opens "
                f"the task's browser in the console, where they do it; {carry_on}{fresh}{PASSWORD_FIRST}")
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
                f"finished run `stealthbox close {identifier}`.")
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
