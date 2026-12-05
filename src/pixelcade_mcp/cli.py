"""mcp-server-pixelcade: an MCP server for a Pixelcade LED marquee.

Commands:
  serve      run the MCP server: stdio (the default), or --http for a long-lived service
             behind Cloudflare Access (remote.py)
  doctor     check every layer between here and pixelweb (`check` is an alias)
  simulate   run a fake pixelweb to try things without one
  call       call one tool exactly as the model would, and print the result
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
import sys
from pathlib import Path

from . import __version__, remote
from .client import PixelcadeClient
from .config import flag, load_settings
from .logsafe import setup_logging


def _setup_logging(args: argparse.Namespace) -> None:
    """stderr only (stdout belongs to the MCP stdio transport), redacted: LAN addresses are masked
    unless --no-redact / PIXELCADE_LOG_UNREDACTED=1; tokens and passwords always are."""
    debug = getattr(args, "debug", False) or flag(os.environ.get("PIXELCADE_DEBUG"))
    # The server logs each request at INFO; for one-shot commands that's noise next to their output.
    quiet = args.cmd in ("doctor", "check", "call", "simulate")
    level = logging.DEBUG if debug else (logging.WARNING if quiet else logging.INFO)
    setup_logging(level, redacted=not _unredacted(args))
    if not debug:
        logging.getLogger("httpx").setLevel(logging.WARNING)


def _unredacted(args: argparse.Namespace) -> bool:
    return bool(getattr(args, "no_redact", False)) or flag(os.environ.get("PIXELCADE_LOG_UNREDACTED"))


async def _cmd_doctor(args: argparse.Namespace) -> int:
    from .doctor import render, run_doctor, to_json

    report = await run_doctor(load_settings(), timeout=args.timeout)
    redacted = not _unredacted(args)
    print(to_json(report, redacted) if args.json else render(report, redacted, verbose=args.verbose))
    return 0 if report.ok else 1


async def _cmd_simulate(args: argparse.Namespace) -> int:
    from .sim.fake_pixelweb import FakePixelweb

    fake = FakePixelweb(port=args.port)
    # Echo each request, so you can see what a tool call would put on the marquee, and flag the ones
    # that arrive while the marquee is locked (PX-ATTRACT-LOCK): those change nothing until a stop.
    fake.on_request = lambda raw: print(f"  pixelweb <- GET {raw}{'  [locked]' if fake.locked else ''}", flush=True)
    fake.start()
    print(f"Simulated pixelweb: {fake.url} (V2 LED marquee, 90 Pulse LEDs, frontend on mame/digdug)")
    if args.write_config:
        d = Path(args.write_config)
        d.mkdir(parents=True, exist_ok=True)
        (d / "config.json").write_text(json.dumps({"url": fake.url, "name": "Simulated Pixelcade"}, indent=2))
        print(f"\nWrote {d / 'config.json'}. In another terminal:\n  export PIXELCADE_CONFIG_DIR={d}")
    else:
        print(f"\nIn another terminal:\n  export PIXELCADE_URL={fake.url}")
    print('  mcp-server-pixelcade doctor\n  mcp-server-pixelcade call show_text text="GAME NIGHT" color=cyan')
    print("\nRequests show up below. Ctrl+C to stop.\n")
    try:
        while True:
            await asyncio.sleep(3600)
    finally:
        fake.stop()


def _parse_args(raw_args: list[str]) -> dict[str, str] | None:
    out: dict[str, str] = {}
    for pair in raw_args:
        key, sep, raw = pair.partition("=")
        if not sep:
            print(f"arguments are key=value, got {pair!r}", file=sys.stderr)
            return None
        out[key] = raw
    return out


_JSON_TYPES: tuple[tuple[type, str], ...] = (
    (bool, "boolean"),  # before int: True is an int too
    (int, "integer"),
    (float, "number"),
    (list, "array"),
    (dict, "object"),
    (type(None), "null"),
)


def _schema_types(schema: object) -> set[str]:
    """Every JSON type a property's schema accepts, through anyOf/oneOf and const/enum."""
    if not isinstance(schema, dict):
        return set()
    found: set[str] = set()
    declared = schema.get("type")
    found.update([declared] if isinstance(declared, str) else declared or [])
    if "const" in schema or "enum" in schema:
        values = schema.get("enum", [schema.get("const")])
        found.update("string" if isinstance(v, str) else "integer" if isinstance(v, int) else "other" for v in values)
    for key in ("anyOf", "oneOf"):
        for sub in schema.get(key, []):
            found |= _schema_types(sub)
    return found


def _typed_args(raw: dict[str, str], input_schema: dict[str, object]) -> dict[str, object]:
    """Decode key=value as JSON (lock=true -> True, loops=3 -> 3) unless the tool takes text there.

    rom=1942 stays the string "1942": a ROM name that looks like a number is still a name.
    """
    props = input_schema.get("properties")
    props = props if isinstance(props, dict) else {}
    out: dict[str, object] = {}
    for key, text in raw.items():
        try:
            value: object = json.loads(text)
        except json.JSONDecodeError:
            out[key] = text  # text=hello -> a string
            continue
        accepts = _schema_types(props.get(key))
        kind = next((name for t, name in _JSON_TYPES if isinstance(value, t)), "string")
        if "string" in accepts and kind not in accepts and not (kind == "integer" and "number" in accepts):
            value = text
        out[key] = value
    return out


async def _cmd_call(tool: str, raw_args: list[str]) -> int:
    """One tool call through the real MCP layer, as the model would make it."""
    from mcp import Client

    from .server import mcp

    tool_args = _parse_args(raw_args)
    if tool_args is None:
        return 2
    async with Client(mcp) as c:
        if tool == "tools":
            for t in (await c.list_tools()).tools:
                print(f"{t.name:<28} {(t.description or '').splitlines()[0]}")
            return 0
        schemas = {t.name: t.input_schema for t in (await c.list_tools()).tools}
        target_tool = tool
        if target_tool not in schemas:
            if f"pixelcade_{target_tool}" in schemas:
                target_tool = f"pixelcade_{target_tool}"
            elif target_tool in ("status", "get_status") and "pixelcade_get_status" in schemas:
                target_tool = "pixelcade_get_status"
        result = await c.call_tool(target_tool, _typed_args(tool_args, schemas.get(target_tool) or {}))
    if result.is_error:
        print(" ".join(getattr(part, "text", "") for part in result.content) or "error", file=sys.stderr)
        return 1
    body = result.structured_content
    if isinstance(body, dict) and set(body) == {"result"}:
        body = body["result"]
    print(json.dumps(body, indent=2, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mcp-server-pixelcade", description=__doc__.split("\n\n")[0])
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--debug", action="store_true", help="debug logging (PIXELCADE_DEBUG=1)")
    common.add_argument(
        "--no-redact",
        action="store_true",
        help="show LAN addresses in logs and doctor output (PIXELCADE_LOG_UNREDACTED=1); secrets stay hidden",
    )
    sub = parser.add_subparsers(dest="cmd")
    serve = sub.add_parser("serve", parents=[common], help="run the MCP server (stdio; --http for a service)")
    serve.add_argument("--dry-run", action="store_true", help="read pixelweb, change nothing (PIXELCADE_DRY_RUN=1)")
    remote.add_http_arguments(serve, default_port=8718, default_path="/pixelcade/mcp")
    for name in ("doctor", "check"):
        doc = sub.add_parser(name, parents=[common], help="check every layer between here and pixelweb")
        doc.add_argument("--json", action="store_true", help="the full report as JSON (all assumption lists)")
        doc.add_argument("-v", "--verbose", action="store_true", help="list each not-yet-confirmed assumption")
        doc.add_argument("--timeout", type=float, default=5.0)
    sim = sub.add_parser("simulate", parents=[common], help="run a fake pixelweb to try things without one")
    sim.add_argument("--port", type=int, default=0, help="port to listen on (default: any free one)")
    sim.add_argument("--write-config", metavar="DIR", help="write a config.json pointing at the fake to DIR")
    cal = sub.add_parser("call", parents=[common], help="call one tool as the model would; `call tools` lists them")
    cal.add_argument("tool")
    cal.add_argument("args", nargs="*", help="key=value (values are JSON when they parse: loops=3 lock=true)")
    cal.add_argument("--dry-run", action="store_true", help="change nothing")
    return parser


async def check_health() -> bool:
    """Is pixelweb reachable? This is what /healthz reports, so a supervisor or Cloudflare sees the server go
    unhealthy when the arcade does. While the server runs, its lifespan has made the shared client, and this
    reuses it. Before any MCP session has started, it makes a short-lived client, so /healthz still answers."""
    from . import server  # late, like main: the server module builds the MCP app, which other commands don't need

    if server._client is not None:
        return bool((await server._client.status())["reachable"])
    client = PixelcadeClient(load_settings())
    try:
        return bool((await client.status())["reachable"])
    finally:
        await client.aclose()


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    _setup_logging(args)
    if getattr(args, "dry_run", False):
        os.environ["PIXELCADE_DRY_RUN"] = "1"  # read by load_settings() in the server's lifespan

    if args.cmd in ("doctor", "check"):
        sys.exit(asyncio.run(_cmd_doctor(args)))
    if args.cmd == "simulate":
        with contextlib.suppress(KeyboardInterrupt):
            sys.exit(asyncio.run(_cmd_simulate(args)))
        sys.exit(0)
    if args.cmd == "call":
        sys.exit(asyncio.run(_cmd_call(args.tool, args.args)))

    from .server import mcp  # imported late: doctor and simulate don't need the server code

    if getattr(args, "http", False):  # absent when no subcommand was given: plain `mcp-server-pixelcade` is stdio
        try:
            remote.serve_http(mcp, remote.http_config(args), health_check=check_health)
        except remote.ConfigError as exc:
            parser.exit(2, f"mcp-server-pixelcade: {exc}\n")
    else:
        mcp.run()  # stdio: JSON-RPC over stdin/stdout
