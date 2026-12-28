"""The human-readable form of every answer: plain, short, stable. No colour, no spinners."""

from __future__ import annotations

import time

SPEAKERS = {"caller": "caller", "user": "owner", "stealthbox": "stealthbox", "system": "system"}
LIST_MESSAGE_WIDTH = 48


def indented(text: str, prefix: str) -> str:
    return text.replace("\n", "\n" + " " * len(prefix))


def clock(seconds: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(seconds)) + " UTC"


def shortened(text: str, width: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= width else text[:width - 3] + "..."


def state_label(task: dict) -> str:
    """The one word the lists use: the state, or for a finished task the outcome."""
    if task["state"] == "stopped" and task["result"] is not None:
        return task["result"]["outcome"]
    return task["state"]


def describe_state(task: dict) -> str:
    if task["state"] == "working":
        return "working (the owner has the browser)" if task["paused"] else "working"
    if task["state"] == "waiting":
        return f"waiting for the {'owner' if task['waiting']['for'] == 'user' else 'caller'}"
    if task["result"] is None:
        return "stopped (no message yet)"
    result = task["result"]
    why = f", {result['why']}" if result["why"] else ""
    return f"stopped ({result['outcome']}{why})"


def conversation_line(entry: dict) -> str | None:
    kind, sender = entry["kind"], SPEAKERS[entry["from"]]
    if kind == "message":
        prefix = f"  {sender}: "
        return prefix + indented(entry["text"], prefix)
    if kind == "question":
        prefix = f"  stealthbox asks the {'owner' if entry['for'] == 'user' else 'caller'}: "
        return prefix + indented(entry["text"], prefix)
    if kind == "result":
        why = f", {entry['why']}" if entry.get("why") else ""
        prefix = f"  stealthbox ({entry['outcome']}{why}): "
        return prefix + indented(entry["text"], prefix)
    if kind == "note":
        return f"  note: {entry['text']}"
    if kind == "stop":
        return f"  {sender} stopped the run"
    if kind == "paused":
        return "  the owner took over the browser"
    if kind == "resumed":
        return "  the owner handed the browser back"
    if kind == "closed":
        return f"  {sender} closed the task"
    return None


def conversation(task: dict) -> list[str]:
    """Every entry worth reading, except the question or result the task now ends in: that has its own block."""
    entries = task["entries"]
    current = None
    if task["state"] != "working":
        for index, entry in enumerate(entries):
            if entry["kind"] in ("question", "result"):
                current = index
    lines = [conversation_line(entry) for index, entry in enumerate(entries) if index != current]
    return [line for line in lines if line is not None]


def total_cost(task: dict) -> float:
    return sum(entry.get("cost_usd") or 0.0 for entry in task["entries"])


def current_block(task: dict) -> list[str]:
    if task["state"] == "waiting":
        question = task["waiting"]
        lines = [f"Question for the {'owner' if question['for'] == 'user' else 'caller'}:",
                 "  " + indented(question["text"], "  ")]
        if question["url"] is not None:
            lines.append(f"Link: {question['url']}")
        return lines
    if task["state"] == "stopped" and task["result"] is not None:
        result = task["result"]
        heading = {"done": "Answer:", "failed": "Failed:", "cancelled": "Cancelled:"}[result["outcome"]]
        lines = [heading, "  " + indented(result["text"], "  ")]
        if result["files"]:
            lines.append(f"Files, in {task['files_folder']}:")
            lines.extend(f"  {name}" for name in result["files"])
        return lines
    return []


def render_task(task: dict, next_step: str) -> str:
    lines = [f"Task {task['id']}", f"State: {describe_state(task)}"]
    if task["browser"]:
        lines.append(f"Browser: {task['browser']}")
    if task["site"]:
        lines.append(f"Site: {task['site']}")
    cost = total_cost(task)
    if cost:
        lines.append(f"Cost: ${cost:.4f}")
    history = conversation(task)
    if history:
        lines += ["", "Conversation:", *history]
    block = current_block(task)
    if block:
        lines += ["", *block]
    lines += ["", f"Next: {next_step}"]
    return "\n".join(lines)


def render_task_list(tasks: list[dict]) -> str:
    if not tasks:
        return "No tasks.\nNext: start one with `stealthbox chat \"<message>\"`."
    lines = [f"{'ID':<36}  {'STATE':<9}  {'SITE':<20}  {'FIRST MESSAGE':<{LIST_MESSAGE_WIDTH}}  WHEN"]
    for task in tasks:
        lines.append(f"{task['id']:<36}  {state_label(task):<9}  {task['site'] or '-':<20}  "
                     f"{shortened(task['message'] or '-', LIST_MESSAGE_WIDTH):<{LIST_MESSAGE_WIDTH}}  "
                     f"{clock(task['updated'])}")
    return "\n".join(lines)


def yes_no(value: bool) -> str:
    return "yes" if value else "no"


def render_status(status: dict, next_step: str | None) -> str:
    lines = [
        f"Stealthbox {status['version']}",
        f"Ready: {yes_no(status['ready'])}",
        f"Model key: {'set' if status['model_key_set'] else 'not set (optional: only stealthbox chat needs it; add it in the console Settings or run: stealthbox key)'}",
        f"Console password: {'set' if status['console_password_set'] else 'not set (optional: the console opens on this computer only; run: stealthbox password)'}",
        f"Console: {status['console_url']}",
        f"Share: {status['share_url'] or 'not shared (run: stealthbox share)'}",
    ]
    if next_step:
        lines.append(f"Next: {next_step}")
    return "\n".join(lines)


def render_opened(browser: dict, next_step: str) -> str:
    return "\n".join([f"Browser {browser['id']}", f"CDP: {browser['cdp']}", f"Input: {browser['input']}",
                      f"Egress: {browser['egress']}", "", f"Next: {next_step}"])


def render_proxy_list(proxies: list[dict], next_step: str) -> str:
    if not proxies:
        return f"No proxies.\nNext: {next_step}"
    lines = [f"{'EGRESS':<24}  {'PLACE':<20}  COUNTRY"]
    for proxy in proxies:
        lines.append(f"{proxy['egress']:<24}  {proxy['place'] or '-':<20}  {proxy['country'] or '-'}".rstrip())
    return "\n".join([*lines, f"Next: {next_step}"])


def render_browser_list(browsers: list[dict]) -> str:
    if not browsers:
        return "No browsers are open.\nNext: open one with `stealthbox open`."
    lines = [f"{'ID':<24}  {'OPENED':<20}  {'HELD':<4}  {'HELPING':<20}  PAGE"]
    for browser in browsers:
        page = shortened(browser["url"] or "-", LIST_MESSAGE_WIDTH)
        lines.append(f"{browser['id']:<24}  {clock(browser['opened']):<20}  {yes_no(browser['held']):<4}  "
                     f"{browser['helping'] or '-':<20}  {page}")
    return "\n".join(lines)
