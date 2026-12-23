"""Keep the tool names in the docs in step with the server."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from pixelcade_mcp.server import mcp

ROOT = Path(__file__).parent.parent
# `mcp-server-pixelcade call [--option ...] <tool>`, or `call <tool>` in backticks; `call tools` lists the tools
CALL = re.compile(r"(?:mcp-server-pixelcade |`)call (?:--[a-z-]+ )*(?!tools\b)([a-z]\w*)")
TABLE_ROW = re.compile(r"^\| `(pixelcade_\w+)` +\|", re.M)


async def tool_names() -> set[str]:
    return {tool.name for tool in await mcp.list_tools()}


@pytest.mark.anyio
@pytest.mark.parametrize("doc", ["README.md", "HARDWARE_VALIDATION.md"])
async def test_documented_commands_name_real_tools(doc):
    called = set(CALL.findall((ROOT / doc).read_text()))
    assert called, "no `call` commands found: has the wording changed?"
    # The CLI adds the prefix to a short name.
    names = await tool_names()
    assert {name if name in names else f"pixelcade_{name}" for name in called} <= names


@pytest.mark.anyio
async def test_readme_table_lists_every_tool():
    assert set(TABLE_ROW.findall((ROOT / "README.md").read_text())) == await tool_names()
