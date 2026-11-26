"""The `stealthbox` command that bots and people run: arguments in, one answer out.

Standard library and `stealthbox.config` only, because it runs inside the container and must start fast.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from collections.abc import Mapping
from pathlib import Path

from stealthbox.client.api import Api
from stealthbox.client.commands import COMMANDS, Command, Context
from stealthbox.client.result import EXIT_FAILED, EXIT_OK, EXIT_USAGE, ClientError, Result, UsageError
from stealthbox.config import Config, ConfigError

LAUNCHER_COMMANDS = ["start", "stop", "update"]
EXIT_CODES = ("Exit codes: 0 it did what was asked (a task that is done, cancelled, waiting or still working is 0), "
              "1 it failed, 2 wrong usage, 3 this computer needs a container engine (from the launcher), "
              "4 the owner must do something first.")


class ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str):
        raise UsageError(message)


def usage_line(command: Command) -> str:
    return " ".join(part for part in ["stealthbox", command.name, command.arguments, "[--json]"] if part)


def command_help(command: Command) -> str:
    return f"Usage: {usage_line(command)}\n\n{command.description}"


def general_help() -> str:
    width = max(len(name) for name in COMMANDS)
    lines = ["Usage: stealthbox <command> [--json]", "", "Commands:"]
    lines.extend(f"  {command.name:<{width}}  {command.description}" for command in COMMANDS.values())
    lines += ["", f"Run on the host, not here: {', '.join(LAUNCHER_COMMANDS)}.",
              "Every command takes --json: it then prints exactly one JSON object on stdout.",
              EXIT_CODES, "Run `stealthbox <command> --help` for one command."]
    return "\n".join(lines)


def help_result(topic: str | None) -> Result:
    if topic is not None and topic not in COMMANDS:
        raise UsageError(f"there is no command {topic}")
    commands = [COMMANDS[topic]] if topic else list(COMMANDS.values())
    listing = [{"name": command.name, "arguments": command.arguments, "description": command.description}
               for command in commands]
    text = command_help(COMMANDS[topic]) if topic else general_help()
    return Result(EXIT_OK, {"commands": listing, "launcher_commands": LAUNCHER_COMMANDS}, text)


def parse(command: Command, arguments: list[str]) -> argparse.Namespace:
    parser = ArgumentParser(prog=f"stealthbox {command.name}", add_help=False, allow_abbrev=False)
    parser.add_argument("--json", action="store_true")
    command.configure(parser)
    return parser.parse_args(arguments)


def context_from(environ: Mapping[str, str]) -> Context:
    try:
        config = Config.from_environment(environ)
    except ConfigError as error:
        raise ClientError(str(error), "Run the command through the `stealthbox` launcher, which sets it up.") from error
    api = Api(f"http://127.0.0.1:{config.api_port}", Path(config.data_dir) / "api-token", config.client_request_seconds)
    return Context(api, config.longest_wait_seconds, config.link_seconds, config.share_request_seconds,
                   config.client_open_seconds)


def execute(argv: list[str], environ: Mapping[str, str]) -> Result:
    if not argv:
        raise UsageError("no command given")
    if argv[0] in ("-h", "--help"):
        return help_result(None)
    command = COMMANDS.get(argv[0])
    if command is None:
        raise UsageError(f"there is no command {argv[0]}")
    arguments = argv[1:]
    if "--help" in arguments or "-h" in arguments:
        return help_result(command.name)
    namespace = parse(command, arguments)
    if command.run is None:
        return help_result(namespace.topic)
    try:
        return command.run(context_from(environ), namespace)
    except KeyError as error:
        raise ClientError(f"the Stealthbox API answered in a shape this client does not know "
                          f"(missing {error})") from error


def emit(result: Result, json_mode: bool) -> None:
    if json_mode:
        print(json.dumps({"ok": result.ok, **result.fields}))
    else:
        print(result.text)


def emit_error(message: str, next_step: str | None, fields: dict, json_mode: bool) -> None:
    if json_mode:
        print(json.dumps({"ok": False, "error": message, "next": next_step, **fields}))
        return
    print(f"Error: {message}", file=sys.stderr)
    if next_step:
        print(f"Next: {next_step}", file=sys.stderr)


def main(argv: list[str] | None = None, environ: Mapping[str, str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    environ = os.environ if environ is None else environ
    json_mode = "--json" in argv
    try:
        result = execute(argv, environ)
    except UsageError as error:
        command = COMMANDS.get(argv[0]) if argv else None
        usage = usage_line(command) if command else "stealthbox <command> [--json]"
        emit_error(f"wrong usage: {error}. Usage: {usage}",
                   f"stealthbox {command.name} --help" if command else "stealthbox help", {}, json_mode)
        return EXIT_USAGE
    except ClientError as error:
        emit_error(error.message, error.next_step, error.fields, json_mode)
        return error.exit_code
    except Exception as error:  # a bug here: the caller still gets one answer, the trace goes to stderr
        traceback.print_exc()
        emit_error(f"the stealthbox client hit a bug: {type(error).__name__}: {error}",
                   "Tell the owner and send them this error; do not retry in a loop.", {}, json_mode)
        return EXIT_FAILED
    emit(result, json_mode)
    return result.exit_code
