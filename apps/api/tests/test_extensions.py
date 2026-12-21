import asyncio
import sys
from pathlib import Path

from app.config import settings
from app.runtime.mcp_client import discover, invoke
from app.runtime.skills_loader import load_skill, skills


def test_real_mcp_server_discovers_only_allowed_tools(tmp_path, monkeypatch):
    program = tmp_path / "server.py"
    program.write_text(
        "from mcp.server.mcpserver import MCPServer\n"
        "mcp = MCPServer('fixture')\n"
        "@mcp.tool()\n"
        "def get_status(topic: str) -> str:\n"
        "    return 'status ' + topic\n"
        "@mcp.tool()\n"
        "def hidden() -> str:\n"
        "    return 'hidden'\n"
        "mcp.run(transport='stdio')\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("SF_DATABASE_URL", "postgresql+psycopg://test@localhost/test")
    monkeypatch.setenv("SF_SIGNING_KEY", "ephemeral-test-signing-key-for-issuer")
    settings.cache_clear()
    monkeypatch.setattr(
        settings(), "mcp_servers", {"fixture": {"command": sys.executable, "args": [str(program)]}}
    )
    try:
        tools = asyncio.run(discover([{"server": "fixture", "tool": "get_status", "scope": "read_only"}]))
        assert set(tools) == {"mcp__fixture__get_status"}
        result = asyncio.run(invoke(tools["mcp__fixture__get_status"], {"topic": "orders"}))
        assert not result["is_error"] and "status orders" in result["result_json"]
    finally:
        settings.cache_clear()


def test_skill_catalog_and_on_demand_body(tmp_path, monkeypatch):
    monkeypatch.setenv("SF_DATABASE_URL", "postgresql+psycopg://test@localhost/test")
    monkeypatch.setenv("SF_SIGNING_KEY", "ephemeral-test-signing-key-for-issuer")
    monkeypatch.setenv("SF_SKILLS_DIR", str(tmp_path))
    settings.cache_clear()
    try:
        skill = Path(tmp_path) / "verify" / "SKILL.md"
        skill.parent.mkdir()
        skill.write_text(
            "---\nname: verify\ndescription: Verify a contract\n---\nRead the source table.", encoding="utf-8"
        )
        assert skills()["verify"][0] == "Verify a contract"
        assert load_skill("verify") == "Read the source table."
    finally:
        settings.cache_clear()
