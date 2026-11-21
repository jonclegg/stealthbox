"""What a command hands back to `main`: the exit code, the JSON fields and the human text."""

from __future__ import annotations

from dataclasses import dataclass

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_OWNER = 0, 1, 2, 4


@dataclass
class Result:
    exit_code: int
    fields: dict                    # the JSON object without "ok"
    text: str                       # what a person reads on stdout

    @property
    def ok(self) -> bool:
        return self.exit_code == EXIT_OK


class ClientError(Exception):
    """A command could not do what was asked. It always says what to do next, or that nothing helps."""

    def __init__(self, message: str, next_step: str | None = None, exit_code: int = EXIT_FAILED,
                 fields: dict | None = None, status: int | None = None):
        super().__init__(message)
        self.message = message
        self.next_step = next_step
        self.exit_code = exit_code
        self.fields = fields or {}
        self.status = status                # the API's HTTP status when it refused, else None



class UsageError(Exception):
    """The command line was wrong."""
