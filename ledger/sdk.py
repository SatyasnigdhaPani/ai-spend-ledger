"""Tag each LLM call with an owner.

    tracker = Tracker(api_key_id="apikey_01...", sink=http_sink("http://localhost:8000"))
    message = tracker.call(client.messages.create, team="Support", feature="ticket-replies",
                           model="claude-opus-5-5", max_tokens=1024,
                           messages=[{"role": "user", "content": "..."}])

Limits:
  * The SDK's own automatic retries are invisible here; only the final result is logged.
  * Streaming is not supported: pass the final message to `record` yourself.
"""
import logging
import uuid
from datetime import datetime, timezone

import httpx

from .models import CallEvent

log = logging.getLogger("ledger")


def _get(obj, name, default=0):
    value = obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)
    return default if value is None else value


def usage_from_response(response) -> tuple[str, dict[str, int]]:
    """Return (provider, token counts) for an Anthropic or OpenAI response."""
    usage = _get(response, "usage", None)
    if usage is None:
        raise ValueError("response has no usage block")
    details = _get(usage, "prompt_tokens_details", None) or _get(usage, "input_tokens_details", None)
    is_openai = details is not None or _get(usage, "prompt_tokens", None) is not None
    if is_openai:  # input counts include cached tokens: take them out
        total = _get(usage, "prompt_tokens", None)
        total = _get(usage, "input_tokens") if total is None else total
        read = _get(details, "cached_tokens") if details else 0
        write = _get(details, "cache_write_tokens") if details else 0
        output = _get(usage, "completion_tokens", None)
        return "openai", {
            "uncached_input": total - read - write, "cache_read": read, "cache_write_5m": write,
            "output": _get(usage, "output_tokens") if output is None else output,
        }
    breakdown = _get(usage, "cache_creation", None)
    if breakdown:
        w5, w1 = _get(breakdown, "ephemeral_5m_input_tokens"), _get(breakdown, "ephemeral_1h_input_tokens")
    else:
        w5, w1 = _get(usage, "cache_creation_input_tokens"), 0
    return "anthropic", {
        "uncached_input": _get(usage, "input_tokens"),
        "cache_read": _get(usage, "cache_read_input_tokens"),
        "cache_write_5m": w5, "cache_write_1h": w1,
        "output": _get(usage, "output_tokens"),
    }


def http_sink(base_url: str, token: str = ""):
    client = httpx.Client(base_url=base_url, timeout=5.0, headers={"X-Ledger-Token": token})

    def send(event: CallEvent) -> None:
        client.post("/api/events", json=[event.model_dump(mode="json")]).raise_for_status()

    return send


class Tracker:
    def __init__(self, api_key_id: str, sink, workspace_id: str = "default"):
        self.api_key_id, self.sink, self.workspace_id = api_key_id, sink, workspace_id

    def _emit(self, **fields) -> None:
        try:
            self.sink(CallEvent(ts=datetime.now(timezone.utc), api_key_id=self.api_key_id,
                                workspace_id=self.workspace_id, **fields))
        except Exception:  # tracking must never break the caller's request
            log.exception("could not record LLM call")

    def record(self, response, *, team: str, feature: str, model: str | None = None):
        provider, tokens = usage_from_response(response)
        request_id = _get(response, "_request_id", None) or _get(response, "id", None) or uuid.uuid4().hex
        self._emit(provider=provider, model=model or _get(response, "model", ""),
                   request_id=request_id, team=team, feature=feature, **tokens)

    def call(self, create, *, team: str, feature: str, **kwargs):
        if kwargs.get("stream"):
            raise ValueError("streaming is not supported; call record() on the final message")
        try:
            response = create(**kwargs)
        except Exception as exc:
            if type(exc).__name__ == "APITimeoutError":
                provider = "openai" if type(exc).__module__.startswith("openai") else "anthropic"
                self._emit(provider=provider, model=kwargs.get("model", ""), status="timeout",
                           request_id=uuid.uuid4().hex, team=team, feature=feature)
            raise
        try:
            self.record(response, team=team, feature=feature, model=kwargs.get("model"))
        except Exception:
            log.exception("could not read usage from response")
        return response
