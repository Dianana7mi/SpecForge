import time

from app.orchestrator.state import SpecForgeState
from app.runtime.schema_validator import ToolError, canonical


def check(state: SpecForgeState, *, tool: bool = False, model: bool = False) -> None:
    budget = state["budget"]
    if time.time() >= budget["deadline_ts"]:
        raise ToolError("TIME_BUDGET", "Run deadline has passed")
    if tool and state.get("used_tool_calls", 0) >= budget["max_tool_calls"]:
        raise ToolError("TOOL_BUDGET", "Tool call limit reached")
    if model:
        # UTF-8 length conservatively bounds the request budget for supported models.
        size = len(canonical(state.get("messages", [])))
        if state.get("used_tokens", 0) + size + 128 > budget["max_tokens"]:
            raise ToolError("TOKEN_BUDGET", "Model request would exceed the run token budget")
