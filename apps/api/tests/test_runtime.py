import json

import pytest

from app.runtime.file_ops import hash_bytes, proposed_content, read_page, target
from app.runtime.llm_adapter import decode_stream, normalize, tool_output
from app.runtime.loop import BUILTINS
from app.runtime.schema_validator import ToolError, digest, validate


@pytest.mark.parametrize(
    "path",
    [
        "../source.py",
        "/source.py",
        "x/../source.py",
        "x//source.py",
        "C:/source.py",
        r"x\source.py",
        ".git/config",
        ".env",
        ".specforge.tmp.fake",
    ],
)
def test_path_must_be_canonical_and_scoped(tmp_path, path):
    with pytest.raises(ToolError, match="relative path"):
        target(tmp_path.resolve(), path)


def test_cannot_edit_partial_file_until_coverage_is_complete(tmp_path):
    root = tmp_path.resolve()
    original = b"head\nunique\nuntouched tail\n"
    (root / "data.txt").write_bytes(original)
    ledger = {}
    params = {
        "path": "data.txt",
        "expected_file_sha256": hash_bytes(original),
        "old_anchor": "unique",
        "new_content": "updated",
    }
    page = read_page(root, "data.txt", 0, 10, ledger)
    assert page["full_sha256"] is None
    with pytest.raises(ToolError) as err:
        proposed_content(root, "edit_file", params, ledger)
    assert err.value.code == "FULL_READ_REQUIRED"
    assert not read_page(root, "data.txt", 11, 99, ledger)["is_complete"]
    assert read_page(root, "data.txt", 10, 99, ledger)["is_complete"]
    assert proposed_content(root, "edit_file", params, ledger)[1] == b"head\nupdated\nuntouched tail\n"
    (root / "data.txt").write_bytes(original + b"outside update")
    with pytest.raises(ToolError) as err:
        proposed_content(root, "edit_file", params, ledger)
    assert err.value.code == "WORKSPACE_DIVERGED"


@pytest.mark.parametrize(
    ("text", "anchor", "error"),
    [
        ("one and one", "one", "ANCHOR_NOT_UNIQUE"),
        ("aaa", "aa", "ANCHOR_NOT_UNIQUE"),
        ("one", "two", "ANCHOR_NOT_FOUND"),
    ],
)
def test_exact_anchor_cardinality(tmp_path, text, anchor, error):
    (tmp_path / "sample").write_text(text, encoding="utf-8")
    ledger = {}
    page = read_page(tmp_path.resolve(), "sample", 0, 500, ledger)
    with pytest.raises(ToolError) as err:
        proposed_content(
            tmp_path.resolve(),
            "edit_file",
            {
                "path": "sample",
                "expected_file_sha256": page["full_sha256"],
                "old_anchor": anchor,
                "new_content": "three",
            },
            ledger,
        )
    assert err.value.code == error


def test_unexpected_params_are_rejected():
    read_tool = next(tool for tool in BUILTINS if tool["name"] == "read_file")
    with pytest.raises(ToolError):
        validate(read_tool["parameters"], {"path": "a.py", "offset": 0, "length": 20, "tenant_id": "forged"})
    assert digest({"a": 1, "b": [2]}) == digest({"b": [2], "a": 1})
    assert digest({"a": 1}) != digest({"a": True})


@pytest.mark.parametrize("protocol", ["responses", "chat_completions"])
def test_call_outputs_are_linked_in_both_protocols(protocol):
    body = (
        {
            "id": "resp",
            "output": [
                {
                    "type": "function_call",
                    "call_id": "c1",
                    "name": "read_file",
                    "arguments": '{"path":"app.py"}',
                }
            ],
        }
        if protocol == "responses"
        else {
            "id": "chat",
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "id": "c1",
                                "type": "function",
                                "function": {"name": "read_file", "arguments": '{"path":"app.py"}'},
                            }
                        ],
                    }
                }
            ],
        }
    )
    reply = normalize(protocol, body)
    assert reply.tool_calls[0].arguments == {"path": "app.py"}
    result = tool_output(protocol, reply.tool_calls[0].call_id, {"content": "data"})
    assert result.get("call_id", result.get("tool_call_id")) == "c1"


def test_chat_stream_joins_tool_arguments_without_displaying_reasoning():
    frames = [
        {
            "id": "chat",
            "choices": [
                {
                    "delta": {
                        "reasoning_content": "private",
                        "content": "Draft ",
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "c1",
                                "function": {"name": "read_file", "arguments": '{"path":'},
                            }
                        ],
                    }
                }
            ],
        },
        {
            "choices": [
                {
                    "delta": {
                        "content": "update",
                        "tool_calls": [{"index": 0, "function": {"arguments": '"app.py"}'}}],
                    },
                    "finish_reason": "tool_calls",
                }
            ]
        },
        {"usage": {"prompt_tokens": 10, "completion_tokens": 5}, "choices": []},
    ]
    seen = []
    parsed = decode_stream(
        "chat_completions", [f"data: {json.dumps(frame)}" for frame in frames], seen.append
    )
    assert "".join(seen) == "Draft update"
    assert parsed.tool_calls[0].arguments == {"path": "app.py"}
    assert parsed.input_tokens + parsed.output_tokens == 15


def test_responses_stream_rejects_missing_final_item():
    with pytest.raises(ToolError, match="ended before"):
        decode_stream(
            "responses", ['data: {"type":"response.output_text.delta","delta":"partial"}'], lambda _: None
        )


def test_symlink_outside(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (tmp_path / "outside").write_text("private")
    try:
        (repo / "alias").symlink_to(tmp_path / "outside")
    except OSError:
        pytest.skip("OS denies creating a symlink in the test directory")
    with pytest.raises(ToolError, match="Symbolic links"):
        target(repo.resolve(), "alias")
