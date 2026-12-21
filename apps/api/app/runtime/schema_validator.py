import hashlib
import json
from typing import Any

from jsonschema import Draft202012Validator


class ToolError(RuntimeError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code


def canonical(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def validate(schema: dict, params: Any) -> dict:
    if not isinstance(params, dict):
        raise ToolError("INVALID_ARGUMENTS", "Tool arguments must be a JSON object")
    try:
        encoded = canonical(params)
    except (ValueError, TypeError) as exc:
        raise ToolError("INVALID_ARGUMENTS", "Arguments are not finite JSON") from exc
    if len(encoded) > 512 * 1024:
        raise ToolError("INVALID_ARGUMENTS", "Tool arguments exceed 512 KiB")
    error = next(Draft202012Validator(schema).iter_errors(params), None)
    if error:
        raise ToolError("INVALID_ARGUMENTS", error.message[:350])
    return params
