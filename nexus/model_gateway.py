"""Model routing, usage accounting, and the hosted structured inference adapter."""

import json
import os
import uuid
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from http.client import HTTPException, HTTPSConnection
from time import monotonic, sleep
from typing import Literal

from .evidence_context import PackedPassage
from .generation import (
    CHAT_SYSTEM,
    SYSTEM,
    AnswerProvider,
    ChatTurn,
    Completion,
    GenerationError,
    LocalLlama,
    parse_chat_reply,
)
from .store import Store

ModelChoice = Literal["local", "openai-sol"]
MAX_REQUEST_BYTES = 32_000
MAX_RESPONSE_BYTES = 1_000_000
DEFAULT_BUDGET_USD = "5.00"
ANSWER_OUTPUT_LIMIT = 2_048


@dataclass(frozen=True)
class HostedModel:
    id: str
    label: str
    input_rate: int
    output_rate: int
    effort: str


# Upper Standard rates in microdollars per token for the supported short inputs.
HOSTED = HostedModel("gpt-6.2-sol", "OpenAI GPT-6.2 Sol", 2, 10, "low")
ANSWER_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["claims"],
    "properties": {"claims": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["text", "ref", "quote"],
        "properties": {key: {"type": "string"} for key in ("text", "ref", "quote")},
    }}},
}
CHAT_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["reply"],
    "properties": {"reply": {"type": "string"}},
}


@dataclass(frozen=True)
class Inference:
    content: str
    status: str
    input_tokens: int
    output_tokens: int


class RemoteError(GenerationError):
    def __init__(self, status: int, code: str, retry_after: float):
        super().__init__("The hosted model could not complete the request.")
        self.status = status
        self.code = code
        self.retry_after = retry_after


def _budget() -> int:
    try:
        dollars = Decimal(os.environ.get("NEXUS_OPENAI_BUDGET_USD", DEFAULT_BUDGET_USD))
        if dollars.is_finite() and 0 <= dollars <= 50:
            return int(dollars * 1_000_000)
    except InvalidOperation:
        pass
    return 0


def _request(key: str, payload: bytes, timeout: float) -> dict:
    session = HTTPSConnection("api.openai.com", timeout=timeout)
    try:
        session.request("POST", "/v1/responses", payload, {
            "Authorization": f"Bearer {key}", "Content-Type": "application/json",
        })
        reply = session.getresponse()
        data = reply.read(MAX_RESPONSE_BYTES + 1)
        if len(data) > MAX_RESPONSE_BYTES:
            raise GenerationError("The hosted response exceeded its size limit.")
        body = json.loads(data)
        if not isinstance(body, dict):
            raise GenerationError("The hosted model returned an unexpected response.")
        if reply.status != 200:
            error = body.get("error")
            code = error.get("code") if isinstance(error, dict) else None
            try:
                retry_after = float(reply.getheader("Retry-After", "1"))
            except ValueError:
                retry_after = 1
            raise RemoteError(reply.status, code or "", retry_after)
        return body
    except (OSError, HTTPException, ValueError) as error:
        raise GenerationError("The hosted request could not be completed.") from error
    finally:
        session.close()


class ModelGateway:
    def __init__(self, store: Store, local: AnswerProvider | None = None):
        self.store = store
        self.local = local if local is not None else LocalLlama()
        self._key = os.environ.get("OPENAI_API_KEY", "").strip()
        self.limit = _budget()

    @property
    def hosted_available(self) -> bool:
        return bool(self._key and self.limit)

    def spent(self) -> int:
        with self.store.connect() as conn:
            return conn.execute(
                "SELECT COALESCE(SUM(charge_microusd), 0) FROM model_usage",
            ).fetchone()[0]

    def settings(self) -> dict:
        local_ready = self.local.ready()
        choices = {"local": {"label": self.local.model_label, "available": local_ready}}
        if self.hosted_available:
            choices["openai-sol"] = {"label": HOSTED.label, "available": True}
        return {
            "available": local_ready or self.hosted_available,
            "local_available": local_ready,
            "models": choices,
            "openai": {"configured": self.hosted_available, "cap_microusd": self.limit, "used_microusd": self.spent()},
        }

    def provider(self, choice: ModelChoice, workspace: str, purpose: str) -> AnswerProvider:
        if choice == "local":
            return self.local
        if choice != "openai-sol" or not self.hosted_available:
            raise GenerationError("OpenAI is unavailable. Configure the server key and a positive budget.")
        return HostedAnswer(self, workspace, purpose)

    def _reserve(self, workspace: str, purpose: str, model: HostedModel, charge: int) -> str:
        call_id = uuid.uuid4().hex
        with self.store.connect(write=True) as conn:
            if conn.execute(
                "SELECT 1 FROM workspaces WHERE id = ? AND owner_id = ?", (workspace, self.store.owner_id),
            ).fetchone() is None:
                raise GenerationError("The model request requires an accessible workspace.")
            spent = conn.execute("SELECT COALESCE(SUM(charge_microusd), 0) FROM model_usage").fetchone()[0]
            if spent + charge > self.limit:
                raise GenerationError("The configured OpenAI spending cap has been reached.")
            conn.execute(
                """INSERT INTO model_usage(id, workspace_id, purpose, model, status, charge_microusd)
                   VALUES (?, ?, ?, ?, 'reserved', ?)""",
                (call_id, workspace, purpose, model.id, charge),
            )
        return call_id

    def _settle(self, call_id: str, status: str, usage: Inference | None, charge: int | None, started: float) -> None:
        with self.store.connect(write=True) as conn:
            conn.execute(
                """UPDATE model_usage
                   SET status = ?, input_tokens = ?, output_tokens = ?, latency_ms = ?,
                       charge_microusd = COALESCE(?, charge_microusd)
                   WHERE id = ? AND status = 'reserved'""",
                (status, usage.input_tokens if usage else None, usage.output_tokens if usage else None,
                 int((monotonic() - started) * 1000), charge, call_id),
            )

    def structured(
        self, workspace: str, purpose: str, instructions: str, data: dict,
        schema: dict, *, max_output: int = ANSWER_OUTPUT_LIMIT, timeout: float = 55, image_url: str | None = None,
    ) -> Inference:
        if not self.hosted_available:
            raise GenerationError("OpenAI is unavailable.")
        model = HOSTED
        text = json.dumps(data, ensure_ascii=False)
        content: str | list[dict] = text
        if image_url is not None:
            if not image_url.startswith("data:image/jpeg;base64,") or len(image_url) > 1_500_000:
                raise GenerationError("The visual input exceeds its size limit.")
            content = [{"type": "input_text", "text": text},
                       {"type": "input_image", "image_url": image_url, "detail": "high"}]
        payload = json.dumps({
            "model": model.id, "store": False, "max_output_tokens": max_output,
            "reasoning": {"effort": model.effort},
            "input": [
                {"role": "developer", "content": instructions},
                {"role": "user", "content": content},
            ],
            "text": {"format": {"type": "json_schema", "name": purpose, "schema": schema, "strict": True}},
        }, ensure_ascii=False).encode()
        textual_bytes = len(payload) - len(image_url or "")
        if textual_bytes > MAX_REQUEST_BYTES or not 64 <= max_output <= 4096 or not 0 < timeout <= 60:
            raise GenerationError("The hosted request exceeds its declared limits.")
        reserved_tokens = textual_bytes + 2048 + (6000 if image_url else 0)
        reservation = reserved_tokens * model.input_rate + max_output * model.output_rate
        call_id = self._reserve(workspace, purpose, model, reservation)
        started = monotonic()
        try:
            try:
                result = _request(self._key, payload, timeout)
            except RemoteError as error:
                remaining = timeout - (monotonic() - started)
                if error.status != 429 or error.code == "insufficient_quota" or not 0 <= error.retry_after < min(1.1, remaining):
                    raise
                sleep(error.retry_after)
                result = _request(self._key, payload, remaining - error.retry_after)
            usage = result["usage"]
            input_tokens, output_tokens = int(usage["input_tokens"]), int(usage["output_tokens"])
            if min(input_tokens, output_tokens) < 0:
                raise ValueError("Negative model usage")
            content = "".join(part["text"] for item in result["output"] if item["type"] == "message"
                              for part in item["content"] if part["type"] == "output_text")
            status = "succeeded" if result.get("status") == "completed" and bool(content) else "incomplete"
            inference = Inference(content, status, input_tokens, output_tokens)
            cost = input_tokens * model.input_rate + output_tokens * model.output_rate
            self._settle(call_id, status, inference, cost, started)
            return inference
        except RemoteError as error:
            definitive = error.status in {400, 401, 403, 404, 413, 422, 429}
            self._settle(call_id, "rejected" if definitive else "uncertain", None, 0 if definitive else None, started)
            raise
        except (GenerationError, KeyError, TypeError, ValueError) as error:
            self._settle(call_id, "uncertain", None, None, started)
            raise GenerationError("The hosted response could not be verified.") from error


class HostedAnswer:
    model_label = HOSTED.label

    def __init__(self, gateway: ModelGateway, workspace: str, purpose: str):
        self.gateway = gateway
        self.workspace = workspace
        self.purpose = purpose

    def ready(self) -> bool:
        return self.gateway.hosted_available

    def complete(self, question: str, evidence: list[PackedPassage]) -> Completion:
        response = self.gateway.structured(
            self.workspace, self.purpose, SYSTEM, {"question": question, "evidence": evidence}, ANSWER_SCHEMA,
        )
        # Preserve usage for incomplete or refused output. The existing verifier provides the abstention.
        content = response.content if response.status == "succeeded" else '{"claims":[]}'
        return Completion(content, response.input_tokens, response.output_tokens, frozenset(p["ref"] for p in evidence))

    def chat(self, question: str, history: list[ChatTurn]) -> str:
        response = self.gateway.structured(
            self.workspace, self.purpose, CHAT_SYSTEM,
            {"recent_conversation": history, "latest_question": question}, CHAT_SCHEMA, max_output=1024,
        )
        if response.status != "succeeded":
            raise GenerationError("The hosted model did not complete its reply.")
        return parse_chat_reply(response.content)
