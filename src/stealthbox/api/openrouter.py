"""Asking OpenRouter whether a pasted key is real, before it is saved."""

from __future__ import annotations

import urllib.error
import urllib.request

KEY_URL = "https://openrouter.ai/api/v1/key"


class KeyRejected(Exception):
    """The key cannot be used. The message is what to tell the person."""


def check_key(key: str, timeout_seconds: float) -> None:
    request = urllib.request.Request(KEY_URL, headers={"Authorization": f"Bearer {key}"})
    try:
        urllib.request.urlopen(request, timeout=timeout_seconds).close()
    except urllib.error.HTTPError as error:
        if error.code == 401:
            raise KeyRejected("OpenRouter does not recognise that key.") from error
        raise KeyRejected(f"OpenRouter answered {error.code}; try again in a moment.") from error
    except urllib.error.URLError as error:
        raise KeyRejected(f"Could not reach OpenRouter to check the key: {error.reason}") from error
    except TimeoutError as error:
        # A connection made, then no answer in time: urllib raises this one bare.
        raise KeyRejected(f"Could not reach OpenRouter to check the key: no answer in {timeout_seconds:g} "
                          f"seconds") from error
