import json
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from typing import Literal

import httpx

from app.config import settings
from app.runtime.schema_validator import ToolError, digest

Protocol = Literal["responses", "chat_completions"]


@dataclass(frozen=True)
class Call:
    call_id: str
    name: str
    arguments: dict


@dataclass(frozen=True)
class ModelResponse:
    text: str
    tool_calls: list[Call]
    input_tokens: int
    output_tokens: int
    raw_provider_id: str
    history_items: list[dict]


def parse_call(call_id: str, name: str, payload: str) -> Call:
    if not call_id or len(call_id) > 128 or not name or len(name) > 128:
        raise ToolError("INVALID_PROVIDER_RESPONSE", "Invalid function call name or ID")
    try:

        def no_constants(value: str) -> None:
            raise ValueError(f"Unexpected JSON literal: {value}")

        arguments = json.loads(payload, parse_constant=no_constants)
    except (TypeError, ValueError) as exc:
        raise ToolError("INVALID_PROVIDER_RESPONSE", "Function arguments are not JSON") from exc
    if not isinstance(arguments, dict):
        raise ToolError("INVALID_PROVIDER_RESPONSE", "Function arguments must be an object")
    return Call(call_id, name, arguments)


def normalize(protocol: Protocol, body: dict) -> ModelResponse:
    usage = body.get("usage") or {}
    if protocol == "responses":
        items = body["output"]
        calls = [
            parse_call(item["call_id"], item["name"], item["arguments"])
            for item in items
            if item.get("type") == "function_call"
        ]
        text = "\n".join(
            part["text"]
            for item in items
            if item.get("type") == "message"
            for part in item.get("content", [])
            if part.get("type") == "output_text"
        )
        tokens = (usage.get("input_tokens", 0), usage.get("output_tokens", 0))
    else:
        message = body["choices"][0]["message"]
        calls = [
            parse_call(item["id"], item["function"]["name"], item["function"]["arguments"])
            for item in message.get("tool_calls") or []
        ]
        text = message.get("content") or ""
        items = [message]
        tokens = (usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
    if len({call.call_id for call in calls}) != len(calls):
        raise ToolError("INVALID_PROVIDER_RESPONSE", "Duplicate function call IDs")
    return ModelResponse(text, calls, *tokens, body.get("id", ""), items)


def tool_output(protocol: Protocol, call_id: str, result: dict) -> dict:
    output = json.dumps(result, ensure_ascii=False)
    if protocol == "responses":
        return {"type": "function_call_output", "call_id": call_id, "output": output}
    return {"role": "tool", "tool_call_id": call_id, "content": output}


def signature(protocol: Protocol, model: str) -> str:
    return digest({"protocol": protocol, "model": model, "base_url": settings().model_base_url.rstrip("/")})


def decode_stream(protocol: Protocol, lines: Iterable[str], on_text: Callable[[str], None]) -> ModelResponse:
    message: dict = {"role": "assistant"}
    calls: dict[int, dict] = {}
    usage: dict[str, int] = {}
    identifier = ""
    finished = False
    for line in lines:
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        event = json.loads(data)
        if protocol == "responses":
            if event.get("type") == "response.output_text.delta":
                on_text(event["delta"])
            elif event.get("type") == "response.completed":
                return normalize(protocol, event["response"])
            elif event.get("type") in {"response.failed", "response.incomplete", "error"}:
                raise ToolError("INCOMPLETE_MODEL_TURN", "Responses stream did not complete")
            continue
        identifier = event.get("id", identifier)
        usage = event.get("usage") or usage
        choices = event.get("choices", [])
        if not choices:
            continue
        choice = choices[0]
        delta = choice.get("delta") or {}
        for key in ("content", "reasoning_content"):
            value = delta.get(key)
            if value:
                message[key] = message.get(key, "") + value
                if key == "content":
                    on_text(value)
        for item in delta.get("tool_calls") or []:
            current = calls.setdefault(
                item["index"], {"type": "function", "function": {"name": "", "arguments": ""}}
            )
            if item.get("id"):
                current["id"] = item["id"]
            function = item.get("function") or {}
            for key in ("name", "arguments"):
                current["function"][key] += function.get(key) or ""
        if choice.get("finish_reason"):
            if choice["finish_reason"] not in {"stop", "tool_calls"}:
                raise ToolError("INCOMPLETE_MODEL_TURN", "Chat Completions stream did not complete")
            finished = True
    if protocol == "responses" or not finished:
        raise ToolError("INCOMPLETE_MODEL_TURN", "Provider stream ended before its final event")
    if calls:
        message["tool_calls"] = [calls[index] for index in sorted(calls)]
    return normalize(protocol, {"id": identifier, "usage": usage, "choices": [{"message": message}]})


def complete(
    protocol: Protocol,
    model: str,
    history: list[dict],
    tools: list[dict],
    max_output: int,
    timeout: float,
    on_text: Callable[[str], None] | None = None,
) -> ModelResponse:
    cfg = settings()
    if cfg.model_api_key is None or not cfg.model_api_key.get_secret_value():
        raise ToolError("MODEL_UNCONFIGURED", "Set SF_MODEL_API_KEY for the Agent provider")
    if protocol == "responses":
        endpoint = "responses"
        payload = {
            "model": model,
            "input": history,
            "tools": [{"type": "function", **t} for t in tools],
            "parallel_tool_calls": False,
            "max_output_tokens": max_output,
            "store": False,
        }
    else:
        endpoint = "chat/completions"
        payload = {
            "model": model,
            "messages": history,
            "tools": [{"type": "function", "function": t} for t in tools],
            "parallel_tool_calls": False,
            "max_tokens": max_output,
        }
    try:
        if on_text is not None:
            payload["stream"] = True
            if protocol == "chat_completions":
                payload["stream_options"] = {"include_usage": True}
            with httpx.stream(
                "POST",
                f"{cfg.model_base_url.rstrip('/')}/{endpoint}",
                json=payload,
                timeout=timeout,
                headers={"Authorization": f"Bearer {cfg.model_api_key.get_secret_value()}"},
            ) as stream:
                stream.raise_for_status()
                if "text/event-stream" in stream.headers.get("content-type", ""):
                    return decode_stream(protocol, stream.iter_lines(), on_text)
                stream.read()
                result = normalize(protocol, stream.json())
                if result.text:
                    on_text(result.text)
                return result
        response = httpx.post(
            f"{cfg.model_base_url.rstrip('/')}/{endpoint}",
            json=payload,
            timeout=timeout,
            headers={"Authorization": f"Bearer {cfg.model_api_key.get_secret_value()}"},
        )
        response.raise_for_status()
        return normalize(protocol, response.json())
    except httpx.HTTPStatusError as exc:
        raise ToolError(
            "MODEL_HTTP_ERROR", f"Model provider returned HTTP {exc.response.status_code}"
        ) from exc
    except httpx.RequestError as exc:
        raise ToolError("MODEL_UNAVAILABLE", type(exc).__name__) from exc
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        raise ToolError("INVALID_PROVIDER_RESPONSE", "Malformed model provider response") from exc


def call_items(calls: list[Call]) -> list[dict]:
    return [asdict(call) for call in calls]
