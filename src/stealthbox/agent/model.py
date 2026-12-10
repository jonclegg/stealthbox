"""The model: the OpenRouter client behind the Model protocol, and reading its answers.

The default model is deepseek/deepseek-v4.1-flash: of the DeepSeek models on OpenRouter
only the Flash line accepts images, and on a grounding probe it was within 5 px of a
button centre where deepseek-v4-flash-vision-exp was 25-65 px off, at a fifth of the
price. Low reasoning effort keeps that accuracy; turning reasoning off loses it.
"""

from __future__ import annotations

import base64
import http.client
import json
import urllib.error
import urllib.request
from pathlib import Path

from stealthbox.agent.types import ModelAccountError, ModelAnswer, ModelError, ModelRequest
from stealthbox.config import Config

TEMPERATURE = 0.1
REASONING_DEFAULT = {"effort": "low"}
REASONING_RETRY = {"effort": "none"}
ASK_AGAIN = "That was not the JSON object. Reply with ONLY the JSON object, as the format above says."
REJECTED_CHARACTERS = 2000
DETAIL_CHARACTERS = 500
NO_KEY = ("No model key is set: paste an OpenRouter key in the console's Settings (Model key), or run "
          "`stealthbox key` and paste it into the page it opens.")
NO_CREDITS = ("Stealthbox's OpenRouter account is out of credits. Add credits at "
              "https://openrouter.ai/settings/credits, then send the message again.")
KEY_REFUSED = ("OpenRouter refused Stealthbox's key (it is wrong or was revoked). Run `stealthbox key` "
               "to paste a working one, then send the message again.")


class OpenRouter:
    """Model calls through OpenRouter's chat completions, with the key in the data folder.
    The key is read at every call, so one the owner sets mid-run is used from then on."""

    def __init__(self, config: Config, key_path: Path):
        self.config = config
        self.key_path = Path(key_path)

    def complete(self, request: ModelRequest) -> ModelAnswer:
        payload = self._post(self._body(request, request.max_tokens, REASONING_DEFAULT))
        choice = payload["choices"][0]
        content = choice["message"].get("content")
        cost = float((payload.get("usage") or {}).get("cost") or 0.0)
        if not content and choice.get("finish_reason") == "length":
            # The reasoning used the whole budget before the answer: doubling max_tokens
            # fed the same reasoning loop for over a minute (Temu, 08.12.2026), and DeepSeek
            # on OpenRouter ignores reasoning.max_tokens (10.12.2026). Retry once with
            # reasoning off so the JSON answer comes back in ~1 s.
            payload = self._post(self._body(request, request.max_tokens, REASONING_RETRY))
            choice = payload["choices"][0]
            content = choice["message"].get("content")
            cost += float((payload.get("usage") or {}).get("cost") or 0.0)
        if not content:
            raise ModelError(f"OpenRouter returned no answer (finish_reason {choice.get('finish_reason')})")
        return ModelAnswer(content=content, cost_usd=cost, reasoning=choice["message"].get("reasoning") or "")

    def _body(self, request: ModelRequest, max_tokens: int, reasoning: dict) -> dict:
        content: list[dict] = [{"type": "text", "text": request.text}]
        if request.image_jpeg is not None:
            image = base64.b64encode(request.image_jpeg).decode()
            content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image}"}})
        if request.closeup_jpeg is not None:
            region = ""
            if request.closeup_box is not None:
                left, top, right, bottom = request.closeup_box
                region = f" (page CSS region x={left}..{right}, y={top}..{bottom})"
            content.append({
                "type": "text",
                "text": (
                    f"Zoomed 2x close-up of the challenge widget{region} with exact page-CSS x and y "
                    "coordinate rulers along the top and left edges (50 px grid lines). Use this close-up "
                    "to read small symbols, rotated characters, pipe openings, or slider gaps clearly, and "
                    "read your action x, y coordinates directly from its ruler numbers."
                ),
            })
            closeup = base64.b64encode(request.closeup_jpeg).decode()
            content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{closeup}"}})
        messages: list[dict] = [{"role": "user", "content": content}]
        if request.rejected is not None:
            # Plain JSON mode does not bind Claude: 26 of its 383 escalated steps (to
            # 17.11.2026) came back as tool-call markup. Asked once more, it answers. A JSON
            # schema would bind it, but Anthropic refuses the answer format's schema as "too
            # complex", after three minutes.
            messages += [{"role": "assistant", "content": request.rejected[:REJECTED_CHARACTERS]},
                         {"role": "user", "content": ASK_AGAIN}]
        return {
            "model": request.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": TEMPERATURE,
            "reasoning": reasoning,
            # The fastest provider, and the same one step after step, so the prompt cache
            # holds. Load-balanced, 15 replayed steps went to seven providers, 8% of the
            # prompt was cached and a call took a 2.6 s median, 15 s at worst; sorted by
            # latency, nearly all went to one, 66-85% cached (06.11.2026).
            "provider": {"sort": "latency"},
            "response_format": {"type": "json_object"},
        }

    def _key(self) -> str:
        key = self.key_path.read_text().strip() if self.key_path.exists() else ""
        if not key:
            raise ModelAccountError(NO_KEY)
        return key

    def _post(self, body: dict) -> dict:
        request = urllib.request.Request(self.config.model_api_url, data=json.dumps(body).encode(), headers={
            "Authorization": f"Bearer {self._key()}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/jonclegg/stealthbox",
            "X-Title": "Stealthbox",
        })
        try:
            with urllib.request.urlopen(request, timeout=self.config.model_timeout_seconds) as response:
                raw = response.read()
        except urllib.error.HTTPError as error:
            detail = error.read().decode(errors="replace")[:DETAIL_CHARACTERS]
            if error.code == 402:
                raise ModelAccountError(NO_CREDITS) from error
            if error.code == 401:
                raise ModelAccountError(KEY_REFUSED) from error
            raise ModelError(f"OpenRouter {error.code}: {detail}") from error
        except (OSError, http.client.HTTPException) as error:
            # URLError and timeouts are OSErrors; a connection dropped mid-answer raises
            # IncompleteRead or RemoteDisconnected.
            raise ModelError(f"OpenRouter did not answer: {error}") from error
        try:
            payload = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ModelError(f"OpenRouter answered with something that is not JSON: {raw[:200]!r}") from error
        if not isinstance(payload, dict) or not payload.get("choices") \
                or not isinstance(payload["choices"][0].get("message"), dict):
            # A provider's error can come back as a 200 with an "error" object and no answer:
            # read as an answer, it crashed a run halfway through a purchase (17.11.2026).
            error = payload.get("error") if isinstance(payload, dict) else None
            raise ModelError(f"OpenRouter answered with no choices: {json.dumps(error or payload)[:DETAIL_CHARACTERS]}")
        return payload


def parse_answer(raw: str) -> dict | None:
    """The JSON object in a model's answer, or None when it holds none (prose, tool-call
    markup). Models other than DeepSeek may wrap the object in a code fence."""
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        answer = json.loads(raw[start:end + 1])
    except json.JSONDecodeError:
        return None
    return answer if isinstance(answer, dict) else None
