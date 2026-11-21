"""The sentence that tells a bot what to do in each state of a task. These are the bot's instructions."""

from __future__ import annotations

from stealthbox.client.result import ClientError

LOCAL_LINK_PREFIX = "http://127.0.0.1"

REMOTE_LINK_NOTE = (
    " The link opens only on the computer running Stealthbox; if the owner is elsewhere run "
    "`stealthbox share` first, then `stealthbox task {id}` for a link that works anywhere.")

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
             "owner the link it prints, then send the message again with `stealthbox chat --task {id} \"<message>\"`.",
    "browser": "The browser stopped answering: send the message again once with "
               "`stealthbox chat --task {id} \"<message>\"`, and if it fails again tell the owner.",
    "interrupted": "A restart cut the run off: send the message again with "
                   "`stealthbox chat --task {id} \"<message>\"`.",
    "error": "Stealthbox hit a bug: send the message again once with `stealthbox chat --task {id} \"<message>\"`, "
             "and if it fails again tell the owner the task id {id}.",
}


def task_next(task: dict) -> str:
    """One instruction for the task as it stands."""
    state = task["state"]
    if state == "working":
        return working(task)
    if state == "waiting":
        return waiting(task)
    if state == "stopped":
        return stopped(task)
    raise ClientError(f"the Stealthbox API sent a task state this client does not know: {state}")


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
                f"`stealthbox chat --task {identifier} \"<answer>\"`.")
    if question["for"] != "user":
        raise ClientError(f"the Stealthbox API sent a question for someone this client does not know: "
                          f"{question['for']}")
    if question["url"] is None:
        return (f"Send the owner task.waiting.text now, then run `stealthbox wait {identifier}`; when they have "
                f"done it in the console the task carries on by itself.")
    sentence = (f"Send the owner task.waiting.text and task.waiting.url in the same message, now; when they press "
                f"Done in the console the task carries on by itself; then run `stealthbox wait {identifier}`.")
    if question["url"].startswith(LOCAL_LINK_PREFIX):
        sentence += REMOTE_LINK_NOTE.format(id=identifier)
    return sentence


def stopped(task: dict) -> str:
    identifier = task["id"]
    result = task["result"]
    if result is None:
        return f"The task has no message yet: send one with `stealthbox chat --task {identifier} \"<message>\"`."
    if result["outcome"] == "done":
        files = " The saved files are listed in task.result.files." if result["files"] else ""
        return (f"The answer is in task.result.text.{files} To follow up run "
                f"`stealthbox chat --task {identifier} \"<message>\"`; when you are finished run "
                f"`stealthbox close {identifier}`.")
    if result["outcome"] == "cancelled":
        return (f"The task was stopped before it finished and nothing more will happen: to go on, send a message "
                f"with `stealthbox chat --task {identifier} \"<message>\"`.")
    if result["outcome"] != "failed":
        raise ClientError(f"the Stealthbox API sent a task outcome this client does not know: {result['outcome']}")
    if result["why"] not in FAILURE_ADVICE:
        raise ClientError(f"the Stealthbox API sent a failure reason this client does not know: {result['why']}")
    return FAILURE_ADVICE[result["why"]].format(id=identifier)


def link_next(kind: str, url: str, secret_name: str, check_command: str) -> str:
    """What to do with a one-time link: the bot hands it over, and never asks for what it unlocks."""
    sentence = (f"Give the owner this link now and tell them to {kind}; never ask for the {secret_name} in chat, "
                f"and never accept it if the owner offers it there.")
    sentence += f" Then run `{check_command}` to check it was saved."
    if url.startswith(LOCAL_LINK_PREFIX):
        sentence += (" The link opens only on the computer running Stealthbox; if the owner is elsewhere run "
                     "`stealthbox share` first, then run this command again for a link that works anywhere.")
    return sentence
