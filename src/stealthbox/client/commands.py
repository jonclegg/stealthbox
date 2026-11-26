"""Every command: what it asks the API and how it answers. `COMMANDS` is the one list that
drives the parser, `stealthbox help` and `stealthbox help --json`."""

from __future__ import annotations

import argparse
import math
import time
import urllib.parse
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from stealthbox.client import guidance, render
from stealthbox.client.api import Api
from stealthbox.client.result import EXIT_FAILED, EXIT_OK, EXIT_OWNER, ClientError, Result, UsageError
from stealthbox.config import Config

NOT_FOUND = 404
DEFAULT_WAIT_SECONDS = Config.client_wait_seconds
POLL_SECONDS = Config.client_poll_seconds


@dataclass
class Context:
    api: Api
    longest_wait_seconds: float
    link_seconds: float
    share_request_seconds: float
    open_request_seconds: float


def quoted(value: str) -> str:
    return urllib.parse.quote(value, safe="")


def non_negative_seconds(raw: str) -> float:
    value = float(raw)
    if value < 0:
        raise argparse.ArgumentTypeError("must be 0 or more")
    return value


def task_result(task: dict) -> Result:
    next_step = guidance.task_next(task)
    text = render.render_task(task, next_step)
    result = task["result"]
    if task["state"] == "stopped" and result is not None and result["outcome"] == "failed":
        error = f"the task failed ({result['why']}): {result['text']}"
        return Result(EXIT_FAILED, {"error": error, "next": next_step, "task": task}, text)
    return Result(EXIT_OK, {"task": task, "next": next_step}, text)


def watch(context: Context, task_id: str, seconds: float) -> dict:
    """The task, once it waits or stops, or as it stands when the time is up."""
    deadline = time.monotonic() + seconds
    path = f"/v1/tasks/{quoted(task_id)}"
    task = context.api.get(f"{path}?after=0&wait=0")
    while task["state"] == "working":
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        wait = min(int(context.longest_wait_seconds), math.ceil(remaining))
        update = context.api.get(f"{path}?after={task['seq']}&wait={wait}", timeout=wait + context.api.request_seconds)
        update["entries"] = task["entries"] + update["entries"]
        task = update
    return task


def existing(api: Api, task_id: str) -> dict | None:
    """The task with all its entries, or None when there is none."""
    try:
        return api.get(f"/v1/tasks/{quoted(task_id)}?after=0")
    except ClientError as error:
        if error.status == NOT_FOUND:
            return None
        raise


def repeats_the_create(task: dict, text: str) -> bool:
    """Whether `text`, sent with no message id, is the task's create run again: it is the
    first message, which is still at work or waiting on its question. Once that message has
    a result, or its question an answer, the same text is a new message (after a failure,
    `next` says to send it again)."""
    entries = task["entries"]
    first = next(entry for entry in entries if entry["kind"] == "message")
    if first["text"] != text:
        return False
    questions = {entry["seq"] for entry in entries if entry["kind"] == "question" and entry["message"] == first["seq"]}
    ended = any(entry["kind"] == "result" and entry["message"] == first["seq"] for entry in entries)
    answered = any(entry["kind"] == "message" and entry.get("answers") in questions for entry in entries)
    return not ended and not answered


def chat(context: Context, arguments: argparse.Namespace) -> Result:
    """Safe to run again when the caller names the task and the message: the same message id
    and text again is a repeat the API answers as before and runs nothing."""
    if not arguments.message.strip():
        raise UsageError("the message is empty")
    api = context.api
    task_id = arguments.task or str(uuid.uuid4())
    current = existing(api, task_id) if arguments.task is not None else None
    browser = {"browser": arguments.browser} if arguments.browser is not None else {}
    if current is not None and arguments.browser is not None and current["browser"] != arguments.browser:
        raise ClientError(f"task {task_id} works in browser {current['browser']}, not in {arguments.browser}")
    if current is None:
        if arguments.browser is None:
            raise UsageError("a new task works in a browser of yours: open one with `stealthbox open` and name it "
                             "with --browser <id>")
        body = {"message": arguments.message}
        if arguments.message_id is not None:
            body["message_id"] = arguments.message_id
        api.put(f"/v1/tasks/{quoted(task_id)}", {**body, **browser})
    elif arguments.message_id is not None or not repeats_the_create(current, arguments.message):
        body = {"id": arguments.message_id or str(uuid.uuid4()), "text": arguments.message}
        if current["state"] == "waiting":
            body["answers"] = current["waiting"]["seq"]
        api.post(f"/v1/tasks/{quoted(task_id)}/messages", {**body, **browser})
    return task_result(watch(context, task_id, arguments.wait))


def wait(context: Context, arguments: argparse.Namespace) -> Result:
    return task_result(watch(context, arguments.task, arguments.seconds))


def task(context: Context, arguments: argparse.Namespace) -> Result:
    return task_result(context.api.get(f"/v1/tasks/{quoted(arguments.task)}"))


def tasks(context: Context, arguments: argparse.Namespace) -> Result:
    listed = context.api.get("/v1/tasks")["tasks"]
    return Result(EXIT_OK, {"tasks": listed}, render.render_task_list(listed))


def stop_task(context: Context, arguments: argparse.Namespace) -> Result:
    context.api.post(f"/v1/tasks/{quoted(arguments.task)}/stop")
    return Result(EXIT_OK, {"task_id": arguments.task, "stopped": True}, f"Stopped the run of task {arguments.task}.")


def close_task(context: Context, arguments: argparse.Namespace) -> Result:
    context.api.post(f"/v1/tasks/{quoted(arguments.task)}/close")
    return Result(EXIT_OK, {"task_id": arguments.task, "closed": True}, f"Closed task {arguments.task}.")


def open_browser(context: Context, arguments: argparse.Namespace) -> Result:
    body = {"site": arguments.site} if arguments.site is not None else {}
    browser = context.api.post("/v1/browsers", body, timeout=context.open_request_seconds)
    next_step = guidance.opened_next(browser)
    return Result(EXIT_OK, {"browser": browser, "next": next_step}, render.render_opened(browser, next_step))


def browsers(context: Context, arguments: argparse.Namespace) -> Result:
    listed = context.api.get("/v1/browsers")["browsers"]
    return Result(EXIT_OK, {"browsers": listed}, render.render_browser_list(listed))


def close(context: Context, arguments: argparse.Namespace) -> Result:
    context.api.post(f"/v1/browsers/{quoted(arguments.browser)}/close", timeout=context.open_request_seconds)
    return Result(EXIT_OK, {"browser_id": arguments.browser, "closed": True}, f"Closed browser {arguments.browser}.")


def hand_over(context: Context, arguments: argparse.Namespace) -> Result:
    """Safe to run again: a browser handed over already answers the same."""
    answer = context.api.post(f"/v1/browsers/{quoted(arguments.browser)}/hand-over")
    console_url = answer.pop("console_url")
    next_step = guidance.handed_over_next(answer, console_url)
    return Result(EXIT_OK, {"browser": answer, "console_url": console_url, "next": next_step},
                  render.render_handed_over(answer, console_url, next_step))


def take_back(context: Context, arguments: argparse.Namespace) -> Result:
    """Safe to run again: a browser not handed over answers the same."""
    browser = context.api.post(f"/v1/browsers/{quoted(arguments.browser)}/take-back")
    next_step = guidance.taken_back_next(browser)
    return Result(EXIT_OK, {"browser": browser, "next": next_step}, render.render_taken_back(browser, next_step))


def status(context: Context, arguments: argparse.Namespace) -> Result:
    current = context.api.get("/v1/status")
    if not current["ready"]:
        next_step = ("Run `stealthbox status` again in a few seconds; if it is still not ready run "
                     "`stealthbox start`.")
        return Result(EXIT_FAILED, {"error": "Stealthbox is not ready", "next": next_step, **current},
                      render.render_status(current, next_step))
    if not current["model_key_set"]:
        next_step = "stealthbox key"
        return Result(EXIT_OWNER, {"error": "the model key is not set", "next": next_step, **current},
                      render.render_status(current, next_step))
    next_step = None
    if not current["console_password_set"]:
        next_step = ("The owner has no console password yet, and the console cannot be opened without one, even on "
                     "this computer; every hand-off to the owner happens there. Get one set before you need it: run "
                     "`stealthbox password` for a link to choose one; if the owner is away from this computer run "
                     "`stealthbox share`, which gives a link through the share to choose it.")
    return Result(EXIT_OK, {**current, "next": next_step}, render.render_status(current, next_step))


def share(context: Context, arguments: argparse.Namespace) -> Result:
    shared = context.api.post("/v1/share", timeout=context.share_request_seconds)
    url = shared["console_url"]
    if url is None:
        password_url = shared["password_url"]
        minutes = context.link_seconds / 60
        next_step = guidance.share_without_password_next(password_url, minutes)
        text = (f"The console is shared, and has no password yet: nobody can open it until the owner chooses one.\n"
                f"Give the owner this link to choose it: {password_url}\n"
                f"Next: {next_step}")
        return Result(EXIT_OK, {**shared, "next": next_step}, text)
    next_step = (f"Send the owner {url} in your message now; the console asks for the console password, which only "
                 f"the owner knows. Stop sharing with `stealthbox unshare` when they ask.")
    text = (f"The console is shared at {url}\n"
            f"It asks for the console password, which only the owner knows. Stop sharing with: stealthbox unshare\n"
            f"Next: {next_step}")
    return Result(EXIT_OK, {**shared, "next": next_step}, text)


def unshare(context: Context, arguments: argparse.Namespace) -> Result:
    context.api.delete("/v1/share")
    return Result(EXIT_OK, {"shared": False}, "Stopped sharing. The old link no longer works.")


def one_time_link(context: Context, body: dict, what: str, secret_name: str, check_command: str,
                  this_command: str) -> Result:
    link = context.api.post("/v1/links", body)
    url = link["url"]
    next_step = guidance.link_next(what, url, secret_name, check_command, this_command)
    minutes = context.link_seconds / 60
    text = (f"Give the owner this link: {url}\n"
            f"It works once and lasts {minutes:g} minutes. Never ask for the {secret_name} in chat.\n"
            f"Next: {next_step}")
    return Result(EXIT_OK, {**link, "next": next_step}, text)


def key(context: Context, arguments: argparse.Namespace) -> Result:
    return one_time_link(context, {"kind": "key"}, "paste the model key into it", "model key", "stealthbox status",
                         "stealthbox key")


def password(context: Context, arguments: argparse.Namespace) -> Result:
    return one_time_link(context, {"kind": "password"}, "choose the console password there", "console password",
                         "stealthbox status", "stealthbox password")


def smoke(context: Context, arguments: argparse.Namespace) -> Result:
    if (arguments.run is None) == (not arguments.sites):
        raise UsageError("name the sites to visit, or --run <id> to keep waiting on an earlier run, not both")
    if arguments.run is None:
        run_id = context.api.post("/v1/smoke", {"sites": arguments.sites})["id"]
    else:
        run_id = arguments.run
    deadline = time.monotonic() + arguments.seconds
    while True:
        report = context.api.get(f"/v1/smoke/{quoted(run_id)}")
        remaining = deadline - time.monotonic()
        if report["state"] != "running" or remaining <= 0:
            break
        time.sleep(min(POLL_SECONDS, remaining))
    if report["state"] == "running":
        next_step = f"Run `stealthbox smoke --run {run_id}` to keep waiting."
        return Result(EXIT_OK, {"run": run_id, "state": "running", "next": next_step},
                      f"The smoke run {run_id} is still going.\nNext: {next_step}")
    if report["state"] != "done":
        raise ClientError(f"the Stealthbox API sent a smoke state this client does not know: {report['state']}")
    results = report["results"]
    reached = [entry for entry in results if entry["reached"]]
    lines = [f"Reached {len(reached)} of {len(results)} sites."]
    for entry in results:
        detail = f"screenshot: {entry['screenshot']}" if entry["reached"] else entry["error"]
        lines.append(f"  {'reached' if entry['reached'] else 'missed':<8}{entry['site']}  {detail}")
    fields = {"run": run_id, "state": "done", "results": results}
    if len(reached) == len(results):
        next_step = "Show the owner the screenshots listed in results[].screenshot."
        return Result(EXIT_OK, {**fields, "next": next_step}, "\n".join([*lines, f"Next: {next_step}"]))
    missed = ", ".join(entry["site"] for entry in results if not entry["reached"])
    next_step = ("Tell the owner which sites were missed; the screenshots of the others, and results[].error, "
                 "say why.")
    return Result(EXIT_FAILED, {"error": f"reached {len(reached)} of {len(results)} sites, missed: {missed}",
                                "next": next_step, **fields}, "\n".join([*lines, f"Next: {next_step}"]))


@dataclass(frozen=True)
class Command:
    name: str
    arguments: str
    description: str
    configure: Callable[[argparse.ArgumentParser], None]
    run: Callable[[Context, argparse.Namespace], Result] | None


def no_arguments(parser: argparse.ArgumentParser) -> None:
    pass


def task_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("task")


def browser_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("browser")


def open_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--site")


def chat_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("message")
    parser.add_argument("--task")
    parser.add_argument("--message-id")
    parser.add_argument("--browser")
    parser.add_argument("--wait", type=non_negative_seconds, default=DEFAULT_WAIT_SECONDS)


def wait_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("task")
    parser.add_argument("--seconds", type=non_negative_seconds, default=DEFAULT_WAIT_SECONDS)


def smoke_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("sites", nargs="*")
    parser.add_argument("--run")
    parser.add_argument("--seconds", type=non_negative_seconds, default=DEFAULT_WAIT_SECONDS)


def help_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("topic", nargs="?")


COMMANDS = {command.name: command for command in [
    Command("status", "", "Is Stealthbox ready, what is set up, where the console is.", no_arguments, status),
    Command("open", "[--site <site>]",
            "Open a browser of your own (on the way out --site needs) and print its id and CDP address.",
            open_arguments, open_browser),
    Command("browsers", "", "List the open browsers: id, address, whether the owner has it, the task helping in it.",
            no_arguments, browsers),
    Command("hand-over", "<browser>",
            "Hand your browser to the owner and print the console link to send them; your input is refused until "
            "you take it back.", browser_argument, hand_over),
    Command("take-back", "<browser>", "Take your browser back once the owner is done: it takes your input again.",
            browser_argument, take_back),
    Command("close", "<browser>", "Close your browser when you are done; its sign-ins are kept.", browser_argument,
            close),
    Command("chat", "\"<message>\" [--browser <id>] [--task <id>] [--message-id <id>] [--wait <seconds>]",
            f"Get unstuck: start a task that works in the front page of your --browser (under --task's id when it is "
            f"new; a new task needs --browser), or send a message to one, wait up to --wait seconds (default "
            f"{DEFAULT_WAIT_SECONDS:g}) and print the task.",
            chat_arguments, chat),
    Command("wait", "<task> [--seconds <n>]",
            f"Keep waiting (default {DEFAULT_WAIT_SECONDS:g} seconds) for a task to stop or ask, and print it.",
            wait_arguments, wait),
    Command("task", "<task>", "Show one task: state, conversation, result or question, files, cost.",
            task_argument, task),
    Command("tasks", "", "List the tasks: id, state, site, first message, when.", no_arguments, tasks),
    Command("stop-task", "<task>", "Stop the run in progress.", task_argument, stop_task),
    Command("close-task", "<task>", "Close a task: it leaves the list.", task_argument, close_task),
    Command("share", "", "Start the console link for other devices and print it; with no console password yet, a link "
            "through it to choose one.", no_arguments, share),
    Command("unshare", "", "Stop the console link for other devices.", no_arguments, unshare),
    Command("key", "", "Print a one-time link for the owner to set the model key.", no_arguments, key),
    Command("password", "", "Print a one-time link for the owner to set the console password.",
            no_arguments, password),
    Command("smoke", "<site> ... [--seconds <n>] | --run <id>",
            f"Visit the sites, wait (default {DEFAULT_WAIT_SECONDS:g} seconds) and print which were reached and the "
            f"screenshots.",
            smoke_arguments, smoke),
    Command("help", "[<command>]", "Print usage; `help --json` prints the command list as JSON.",
            help_arguments, None),
]}
