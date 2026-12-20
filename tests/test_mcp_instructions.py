"""Verify that MCP server instructions and tool schemas include all required guardrails and metadata."""

from __future__ import annotations

import asyncio
import re

from atlas import mcp_server


def _instructions() -> str:
    return mcp_server.INSTRUCTIONS


def test_forbids_direct_cache_reads():
    assert ".atlas/cache" in _instructions()


def test_checkoff_only_after_green_tests():
    """The instruction that matters most: done is the last step, not the first."""
    text = _instructions().lower()
    assert "after tests are green" in text
    assert "last step" in text


def test_spec_is_declared_read_only():
    assert "read-only" in _instructions()


def test_names_all_write_tools():
    for tool in ("atlas_set_status", "atlas_publish", "atlas_sheet_update"):
        assert tool in _instructions(), f"{tool} missing from instructions"


def test_forbids_cell_coordinates():
    text = _instructions()
    assert "row_key" in text
    assert "c14" in text.lower()


def test_only_names_tools_that_exist():
    """Catches invented tool names in the server instructions."""
    existing = {name for name in dir(mcp_server) if name.startswith("atlas_")}
    mentioned = set(re.findall(r"\batlas_[a-z_]+\b", _instructions()))
    unknown = mentioned - existing
    assert not unknown, f"Instructions reference non-existent tools: {sorted(unknown)}"


def test_all_tools_have_annotations_and_parameter_descriptions():
    """Every tool must expose MCP ToolAnnotations and descriptions for all parameters (TDQS)."""
    tools = asyncio.run(mcp_server.mcp.list_tools())
    assert len(tools) == 16
    for tool in tools:
        assert tool.annotations is not None, f"{tool.name} is missing ToolAnnotations"
        assert tool.annotations.title, f"{tool.name} is missing annotations.title"
        assert tool.annotations.readOnlyHint is not None, f"{tool.name} missing readOnlyHint"
        assert tool.annotations.destructiveHint is not None, f"{tool.name} missing destructiveHint"
        assert tool.annotations.idempotentHint is not None, f"{tool.name} missing idempotentHint"
        assert tool.annotations.openWorldHint is not None, f"{tool.name} missing openWorldHint"

        props = (tool.inputSchema or {}).get("properties", {})
        for param_name, param_schema in props.items():
            desc = param_schema.get("description", "")
            assert desc and len(desc) >= 20, (
                f"{tool.name}.{param_name} is missing a detailed description in inputSchema"
            )


def test_all_prompts_registered_and_callable():
    """Verify the 3 workflow MCP prompts are registered on the FastMCP server."""
    prompts = asyncio.run(mcp_server.mcp.list_prompts())
    names = {p.name for p in prompts}
    assert names == {"atlas_onboard", "atlas_task_brief", "atlas_pre_commit_audit"}
    for p in prompts:
        assert p.description and len(p.description) >= 20
        assert p.title



# --------------------------------------------------------------------------
# Tool profile: unusable tools cost context but never help
# --------------------------------------------------------------------------

def _all_names():
    return [tool.name for tool in asyncio.run(mcp_server.mcp.list_tools())]


def test_sheet_tools_hidden_without_spreadsheets(tmp_path, monkeypatch):
    from atlas import indexer

    monkeypatch.delenv("ATLAS_TOOLS", raising=False)
    conn = indexer.open_index(tmp_path)
    names = _all_names()
    visible = set(names) - mcp_server.hidden_tools(conn, names)
    # Default: the work-order + wiring-gate core only.
    assert visible == set(mcp_server.CORE_TOOLS)
    assert not visible & {"atlas_tasks", "atlas_links", "atlas_lint"}


def test_sheet_tools_offered_when_a_spreadsheet_is_bound(tmp_path, monkeypatch):
    from atlas import gdocs, indexer

    monkeypatch.delenv("ATLAS_TOOLS", raising=False)
    conn = indexer.open_index(tmp_path)
    conn.execute(
        "INSERT INTO sync_state(drive_id, name, mime) VALUES ('s1', 'Balancing', ?)",
        (gdocs.SHEET_MIME,),
    )
    names = _all_names()
    visible = set(names) - mcp_server.hidden_tools(conn, names)
    assert visible == set(mcp_server.CORE_TOOLS) | set(mcp_server.SHEET_TOOLS)
    # `core` stays minimal even with a spreadsheet bound.
    assert set(names) - mcp_server.hidden_tools(conn, names, mode="core") == set(mcp_server.CORE_TOOLS)


def test_tool_modes_all_and_core(tmp_path):
    from atlas import indexer

    conn = indexer.open_index(tmp_path)
    names = _all_names()
    assert mcp_server.hidden_tools(conn, names, mode="all") == set()
    core_visible = set(names) - mcp_server.hidden_tools(conn, names, mode="core")
    assert core_visible == set(mcp_server.CORE_TOOLS)
    assert "atlas_set_status" in core_visible and "atlas_code_find" in core_visible


def test_docs_mode_adds_full_text_search_and_outline(tmp_path):
    from atlas import indexer

    conn = indexer.open_index(tmp_path)
    names = _all_names()
    default = set(names) - mcp_server.hidden_tools(conn, names, mode="auto")
    docs = set(names) - mcp_server.hidden_tools(conn, names, mode="docs")
    assert not default & mcp_server.DOC_TOOLS
    assert docs == default | mcp_server.DOC_TOOLS


def test_apply_tool_profile_removes_tools_from_listing():
    from mcp.server.fastmcp import FastMCP

    server = FastMCP("probe")

    @server.tool()
    def keep_me() -> str:
        """Stays."""
        return "x"

    @server.tool()
    def drop_me() -> str:
        """Goes."""
        return "y"

    mcp_server.apply_tool_profile(server, {"drop_me", "not_registered"})
    assert [t.name for t in asyncio.run(server.list_tools())] == ["keep_me"]


def test_server_announces_atlas_version_not_mcp_library_version():
    from atlas import __version__

    assert mcp_server.mcp._mcp_server.version == __version__
