import json
import logging
import os
import time
import uuid
from threading import Lock

import httpx
from langchain_core.callbacks import BaseCallbackHandler

ENDPOINTS = {
    "us": "https://trace-api.newrelic.com/trace/v1",
    "eu": "https://trace-api.eu.newrelic.com/trace/v1",
    "jp": "https://trace-api.jp.nr-data.net/trace/v1",
}
logger = logging.getLogger(__name__)


def _text(value):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text.encode("utf-8")[:3500].decode("utf-8", errors="ignore")


class WeatherTrace(BaseCallbackHandler):
    def __init__(self, thread_id, prompt, key, endpoint):
        self.trace_id = uuid.uuid4().hex
        self.root_id = uuid.uuid4().hex[:16]
        self.key = key
        self.endpoint = endpoint
        self.capture_content = os.getenv("NEW_RELIC_CAPTURE_CONTENT", "").lower() == "true"
        self.lock = Lock()
        self.active = {}
        self.spans = []
        root_attributes = {"gen_ai.agent.id": "weather", "gen_ai.agent.name": "weather"}
        if self.capture_content:
            root_attributes["gen_ai.input.messages"] = _text(prompt)
        self._start(self.root_id, "invoke_agent weather", "invoke_agent", root_attributes)
        self.common = {
            "service.name": os.getenv("NEW_RELIC_SERVICE_NAME", "akto-weather-agent"),
            "gen_ai.conversation.id": _text(thread_id),
        }

    @classmethod
    def configured(cls, thread_id, prompt):
        key = os.getenv("NEW_RELIC_LICENSE_KEY", "").strip()
        if not key:
            return None
        endpoint = ENDPOINTS.get(os.getenv("NEW_RELIC_REGION", "us").lower())
        if not endpoint:
            logger.warning("Unsupported New Relic region. Use us, eu, or jp.")
            return None
        return cls(thread_id, prompt, key, endpoint)

    def _start(self, run_id, name, operation, attributes):
        with self.lock:
            span_id = self.root_id if run_id == self.root_id else uuid.uuid4().hex[:16]
            self.active[run_id] = (span_id, time.time_ns() // 1_000_000, time.monotonic(), {
                "name": name, "gen_ai.operation.name": operation, **attributes,
            })

    def _end(self, run_id, attributes=None):
        with self.lock:
            active = self.active.pop(run_id, None)
            if not active:
                return
            span_id, timestamp, started, fields = active
            fields.update(attributes or {})
            fields["duration.ms"] = (time.monotonic() - started) * 1000
            if span_id != self.root_id:
                fields["parent.id"] = self.root_id
            self.spans.append({"id": span_id, "trace.id": self.trace_id, "timestamp": timestamp, "attributes": fields})

    def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs):
        fields = {"gen_ai.request.model": os.getenv("OPENAI_MODEL", "openai.gpt-oss-20b")}
        if self.capture_content:
            fields["gen_ai.input.messages"] = _text([
                {"role": message.type, "content": message.content} for turn in messages for message in turn
            ])
        self._start(run_id, "chat", "chat", fields)

    def on_llm_end(self, response, *, run_id, **kwargs):
        fields = {}
        message = next((g.message for group in response.generations for g in group if hasattr(g, "message")), None)
        if message is not None:
            for key in ("input_tokens", "output_tokens"):
                value = (getattr(message, "usage_metadata", None) or {}).get(key)
                if isinstance(value, int):
                    fields[f"gen_ai.usage.{key}"] = value
            if self.capture_content:
                fields["gen_ai.output.messages"] = _text({
                    "content": message.content, "tool_calls": getattr(message, "tool_calls", []),
                })
        self._end(run_id, fields)

    def on_llm_error(self, error, *, run_id, **kwargs):
        self._end(run_id, {"error": True})

    def on_tool_start(self, serialized, input_str, *, run_id, inputs=None, **kwargs):
        tool = (serialized or {}).get("name", "tool")
        fields = {"gen_ai.tool.name": tool}
        if self.capture_content:
            fields["gen_ai.tool.call.arguments"] = _text(inputs if inputs is not None else input_str)
        self._start(run_id, f"execute_tool {tool}", "execute_tool", fields)

    def on_tool_end(self, output, *, run_id, **kwargs):
        fields = {"error": True} if getattr(output, "status", None) == "error" else {}
        if self.capture_content:
            fields["gen_ai.tool.call.result"] = _text(getattr(output, "content", output))
        self._end(run_id, fields)

    def on_tool_error(self, error, *, run_id, **kwargs):
        self._end(run_id, {"error": True})

    def finish(self, reply):
        fields = {"error": True} if reply is None else {}
        if reply is not None and self.capture_content:
            fields["gen_ai.output.messages"] = _text(reply)
        self._end(self.root_id, fields)
        payload = [{"common": {"attributes": self.common}, "spans": self.spans}]
        try:
            response = httpx.post(self.endpoint, headers={"Api-Key": self.key}, json=payload, timeout=5.0)
            if response.status_code == 202:
                logger.info("New Relic accepted weather trace %s (%d spans)", self.trace_id, len(self.spans))
                return self.trace_id
            logger.warning("New Relic rejected weather trace %s (HTTP %d)", self.trace_id, response.status_code)
        except httpx.HTTPError as exc:
            logger.warning("New Relic export failed for weather trace %s (%s)", self.trace_id, type(exc).__name__)
        return None
