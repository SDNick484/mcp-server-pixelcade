"""MCP tool definitions: a typed, allow-listed slice of the pixelweb REST API.

How a decorated function becomes a tool the model can call:
  - ``@mcp.tool()`` registers it; it then appears in the client's ``tools/list``.
  - The function's *docstring* becomes the tool's ``description``. It is the
    model's only documentation, so it is written for the model, not for us.
  - The *signature* becomes the ``inputSchema`` (JSON Schema): ``Literal`` turns
    into an enum, ``Field(ge=..., le=...)`` into minimum/maximum, and defaults
    make arguments optional. The SDK validates every call against it.
  - The *return type* becomes the ``outputSchema`` when it is structured
    (a TypedDict, model or dict), and the value is sent as structured content.

What is deliberately NOT reachable from here, even though pixelweb serves it:
``/quit``, ``/reboot``, ``/shutdown`` (stop the listener or the arcade),
``/arcade/write`` (writes the marquee's SD card), ``/upload*``, ``/settings``,
``/update/*``, ``/ledstrip/numpixels`` (strip hardware config), and the OAuth
and Vestaboard endpoints. Every path is built in this file from constants plus
validated, percent-encoded segments, so no argument can name another endpoint.
"""

from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Literal, NotRequired, TypeVar

from mcp.server import MCPServer
from pydantic import Field
from typing_extensions import TypedDict

from . import config as cfg
from .client import (
    DEFAULT_MARQUEE_SINCE,
    Artwork,
    CurrentGame,
    EventEffect,
    PixelcadeClient,
    PixelcadeError,
    Query,
    Status,
    build_path,
    parse_artwork,
    parse_current_game,
    parse_event_effects,
)
from .config import ClockStyle, SportsLeague, load_settings
from .effects import EFFECTS, PATTERNS, EffectCategory
from .limits import MARQUEE, PULSE, WIDGET, bucket
from .lookup import suggest, unknown_with_suggestions
from .ratelimit import TokenBucket, refusal
from .remote import request_state_security, tier
from .tools import ACT, ACT_IDEMPOTENT, READ_ONLY, trim_tools

log = logging.getLogger(__name__)

_client: PixelcadeClient | None = None


# ASSUMPTION PX-CURRENTGAME: pixelweb's /currentgame is whichever game or system marquee was shown last,
# by the frontend's hooks or by this server, so it can't say what the *frontend* last showed once we've
# shown something. The server keeps that itself: before each of its own marquees it reads /currentgame,
# and anything there that it didn't put there came from the frontend.
@dataclass
class _Marquees:
    ours: tuple[str, str | None] | None = None  # the game or system marquee this server showed last
    frontend: CurrentGame | None = None  # the last one seen that this server didn't show


_marquees = _Marquees()

# One token bucket per group of tools (limits.py has the rates). Module-level so every tool shares them;
# lifespan() replaces them, so each server session starts full, the way _marquees does.
marquee_bucket: TokenBucket = bucket(MARQUEE)
pulse_bucket: TokenBucket = bucket(PULSE)
widget_bucket: TokenBucket = bucket(WIDGET)


def _key(system: str, rom: str | None) -> tuple[str, str | None]:
    return system.lower(), rom.lower() if rom else None


async def _current() -> CurrentGame | None:
    try:
        return parse_current_game(await client().get(["currentgame"]))
    except PixelcadeError as exc:
        log.warning("currentgame failed: %s", exc)
        return None


async def _remember_frontend() -> CurrentGame | None:
    cur = await _current()
    if cur is not None and _key(cur["system"], cur["rom"]) != _marquees.ours:
        _marquees.frontend = cur
    return cur


async def _show_marquee(system: str, rom: str | None, segments: list[str], query: Query, detail: str) -> ActionResult:
    """_send for game and system marquees, which also move pixelweb's /currentgame. A dry run shows
    nothing, so it has nothing to remember and sends nothing at all."""
    if not client().settings.dry_run:
        await _remember_frontend()
    result = await _send(segments, query, detail)
    if result["outcome"] == "done":
        _marquees.ours = _key(system, rom)
    return result


def client() -> PixelcadeClient:
    assert _client is not None, "server lifespan has not started"
    return _client


# pixelweb is plain stateless HTTP, so unlike the Shield there is no
# connection to hold open: the lifespan only creates (and later closes) the
# shared httpx client, which pools connections between calls.
@asynccontextmanager
async def lifespan(_server: MCPServer) -> AsyncIterator[None]:
    global _client, _marquees, marquee_bucket, pulse_bucket, widget_bucket
    _client = PixelcadeClient(load_settings())
    _marquees = _Marquees()
    marquee_bucket = bucket(MARQUEE)
    pulse_bucket = bucket(PULSE)
    widget_bucket = bucket(WIDGET)
    try:
        yield
    finally:
        await _client.aclose()
        _client = None


def reset_rate_limiters() -> None:
    """Reset rate limiting token buckets to full capacity (used in testing)."""
    global marquee_bucket, pulse_bucket, widget_bucket
    marquee_bucket = bucket(MARQUEE)
    pulse_bucket = bucket(PULSE)
    widget_bucket = bucket(WIDGET)


mcp = MCPServer(
    "pixelcade",
    instructions=(
        "Controls a Pixelcade LED marquee (128x32 or 128x64 pixels) on an arcade cabinet, and optional Pixelcade Pulse "
        "LED strips, speaker rings, and matrices through Pixelcade's pixelweb REST API.\n\n"
        "Ecosystem Signal Chain & Topology:\n"
        "- Video / Gaming: Batocera Linux or MiSTer FPGA drives the cabinet monitor and audio.\n"
        "- Marquee Display: Pixelcade acts as the dynamic auxiliary display. When games launch in Batocera or MiSTer, "
        "marquee artwork is updated to reflect the active title.\n"
        "- Lighting & Pulse: Pixelcade Pulse coordinates ambient cabinet lighting and underglow effects.\n"
        "- Call pixelcade_get_status first to check connectivity, active game, and Pulse hardware availability.\n\n"
        # ASSUMPTION PX-FRONTEND, PX-ATTRACT-LOCK
        "Usage Guidelines:\n"
        "- The arcade frontend (e.g., EmulationStation on Batocera) also drives the marquee: scrolling or launching "
        "a game replaces custom marquees and stops widgets.\n"
        "- Use pixelcade_show_current_game to restore the frontend's marquee or "
        "pixelcade_show_default_marquee for the fallback.\n"
        # ASSUMPTION PX-OVERLAY
        "- pixelcade_play_overlay plays a GIF once over the marquee and hands the marquee back by itself: "
        "prefer it for a brief effect instead of replacing the marquee and restoring it.\n"
        "- While screensavers or locked widgets run (lock=True), call pixelcade_stop_widgets to release attract mode."
    ),
    lifespan=lifespan,
    request_state_security=request_state_security(),
)

# Annotations are hints clients use to decide what needs confirmation. Nothing
# here is destructive: every display change is undone by the next one (or by
# the frontend). open_world_hint=False: we only talk to one known device.
_READ = READ_ONLY
_ACT = ACT
_SET = ACT_IDEMPOTENT

T = TypeVar("T")


def _check(fn: Callable[..., T], *args: object) -> T:
    """Run a validator from config.py, turning its complaint into a model-visible error."""
    try:
        return fn(*args)
    except cfg.InvalidValue as exc:
        raise PixelcadeError(str(exc)) from exc


def _throttle(b: TokenBucket, what: str) -> None:
    """Spend one token from ``b``, or refuse the call. Called first in each tool, so no network I/O happens
    before it. ``what`` completes "refusing to ..." in the message, e.g. "show a game's marquee"."""
    wait = b.take()
    if wait > 0:
        raise PixelcadeError(refusal(what, wait))


# --- What an action returns ---------------------------------------------------------
# Every tool that changes something returns an ActionResult, the same shape as the
# sibling servers' (Shield, Onkyo, Batocera...): structured, so a client can read
# `outcome` and `sent` without parsing prose, with `detail` one sentence for the user.
# Failures aren't an outcome: they're isError results (PixelcadeError).
Outcome = Literal["done", "unchanged", "dry_run"]


class ActionResult(TypedDict):
    pixelcade: str  # PIXELCADE_NAME, or pixelweb's address
    outcome: Outcome
    detail: str
    sent: list[str]  # the GETs that went to pixelweb (or, in a dry run, would have)
    warnings: list[str]


def _result(detail: str, sent: list[str], outcome: Outcome = "done") -> ActionResult:
    settings = client().settings
    if outcome == "dry_run":
        detail = f"DRY RUN, nothing sent: {detail}"
    return ActionResult(
        pixelcade=settings.name or settings.url,
        outcome=outcome,
        detail=detail,
        sent=sent,
        warnings=[],
    )


async def _send(segments: list[str], query: Query, detail: str) -> ActionResult:
    """The one place an action reaches pixelweb: honors dry run, then appends pixelweb's reply if it's short."""
    sent = [f"GET {build_path(segments, query)}"]
    if client().settings.dry_run:
        return _result(detail, sent, "dry_run")
    reply = (await client().get(segments, query)).strip()
    if reply and len(reply) <= 200 and "\n" not in reply:
        detail = f"{detail} (pixelweb: {reply})"
    return _result(detail, sent)


# --- Reading ---------------------------------------------------------------
@mcp.tool(title="Get Pixelcade status", annotations=READ_ONLY)
@tier("read")
async def pixelcade_get_status() -> Status:
    """<use_case>
    Report whether the Pixelcade marquee and Pulse lighting controller are reachable,
    software and firmware versions, the game or system marquee last shown by the frontend,
    and Pulse LED strip state.
    </use_case>

    <important_notes>
    - Always call this tool first before sending marquee displays or Pulse commands.
    - When reachable is False, error explains why (e.g. host powered down or network timeout).
    - pulse.responding is False when strips are configured but disconnected or unpowered.
    </important_notes>
    """
    return await client().status()


class ArtworkList(TypedDict):
    folder: str
    total: int  # distinct names in the folder
    matches: int  # after the contains/kind filters
    artwork: list[Artwork]
    truncated: bool
    note: NotRequired[str]  # only when a filter matched nothing: what was searched, close names, a next step


@mcp.tool(title="List marquee artwork", annotations=READ_ONLY)
@tier("read")
async def pixelcade_list_artwork(
    folder: Annotated[
        str,
        Field(
            min_length=1,
            max_length=60,
            description="A Batocera system (mame, snes, nes, neogeo, ...) for its games' marquees; 'console' for "
            "system marquees; 'animations' for play_animation names; 'user' for the user's own uploads.",
        ),
    ],
    contains: Annotated[
        str | None,
        Field(default=None, max_length=60, description="Case-insensitive substring filter, best matches first."),
    ] = None,
    kind: Annotated[
        Literal["any", "still", "animated"],
        Field(description="any, or only names that have a still (PNG/JPG) or an animated (GIF) version."),
    ] = "any",
    limit: Annotated[int, Field(ge=1, le=500, description="Maximum names to return.")] = 100,
) -> ArtworkList:
    """<use_case>
    List available marquee artwork in a folder, indicating whether still (PNG/JPG) or animated (GIF) versions exist.
    </use_case>

    <important_notes>
    - folder is typically a system name ('mame', 'snes', 'nes', 'neogeo', 'genesis') or 'console', 'animations', 'user'.
    - Artwork names can be passed as the rom parameter to pixelcade_show_game_marquee.
    - Use contains to filter titles and reduce payload size.
    </important_notes>
    """
    # ASSUMPTION PX-IMAGES-LIST: the endpoint pixelweb's own artwork browser uses. The documented
    # /arcade/list, /still/list and /animations/list don't exist (PX-LISTS).
    f = _check(cfg.path_segment, folder, "folder", 60)
    try:
        data = await client().post_json(["api", "images", "list"], {"name": f})
    except PixelcadeError as exc:
        if exc.status != 400:
            raise
        known_folders = [
            "mame",
            "snes",
            "nes",
            "neogeo",
            "genesis",
            "megadrive",
            "arcade",
            "console",
            "animations",
            "user",
        ]
        raise PixelcadeError(
            unknown_with_suggestions(
                "Artwork folder",
                f,
                known_folders,
                fallback=(
                    "Folders are named after Batocera systems (mame, snes, ...), plus console, animations and user."
                ),
            ),
            status=400,
        ) from exc
    rows = parse_artwork(data)
    total = len(rows)
    if contains:
        needle = contains.strip().lower()
        rows = sorted((r for r in rows if needle in r["name"].lower()), key=lambda r: _rank(r["name"], needle))
    if kind != "any":
        rows = [r for r in rows if r[kind]]
    result = ArtworkList(folder=f, total=total, matches=len(rows), artwork=rows[:limit], truncated=len(rows) > limit)
    if not rows and total:
        what = f"names containing {contains.strip()!r}" if contains else f"{kind} names"
        if contains and kind != "any":
            what += f" with a {kind} version"
        close = suggest(contains, (r["name"] for r in parse_artwork(data)), limit=5) if contains else []
        hint = f" Closest names: {', '.join(repr(c) for c in close)}." if close else ""
        result["note"] = (
            f"Nothing in {f!r} matched {what} (searched all {total} names).{hint} "
            "Try a shorter or different word, or omit contains and kind to browse."
        )
    return result


def _rank(name: str, needle: str) -> tuple[int, str]:
    """Best matches first: the exact name, then names starting with it, then a word starting with it,
    then anything containing it ('pac' puts pacman before 20pacgal); alphabetical within each."""
    n = name.lower()
    words = re.split(r"[^a-z0-9]+", n)
    tier = 0 if n == needle else 1 if n.startswith(needle) else 2 if any(w.startswith(needle) for w in words) else 3
    return tier, n


class EffectCatalog(TypedDict):
    effects: dict[str, list[str]]
    patterns: dict[str, str]
    zones: list[str]


@mcp.tool(title="List Pulse effects", annotations=READ_ONLY)
@tier("read")
def pixelcade_list_pulse_effects(
    category: Annotated[EffectCategory | None, Field(description="Only this category; omit for all.")] = None,
) -> EffectCatalog:
    """<use_case>
    List available Pixelcade Pulse lighting effect names by category, along with name patterns and named zones.
    </use_case>

    <important_notes>
    - Does not require active hardware or network communication.
    - matrix_* effects target 8x8/8x32 LED matrices; other effects target strips and speaker rings.
    </important_notes>
    """
    chosen = {category: EFFECTS[category]} if category else EFFECTS
    return EffectCatalog(
        effects={k: list(v) for k, v in chosen.items()},
        patterns=dict(PATTERNS),
        zones=sorted(cfg.ZONE_NAMES),
    )


class EventEffectList(TypedDict):
    total: int  # effects pixelweb lists
    matches: int  # after the led_only and contains filters
    effects: list[EventEffect]
    truncated: bool
    note: NotRequired[str]  # only when the filters matched nothing: what was searched and a next step


@mcp.tool(title="List game event effects", annotations=READ_ONLY)
@tier("read")
async def pixelcade_list_event_effects(
    contains: Annotated[
        str | None,
        Field(default=None, max_length=60, description="Case-insensitive substring of the name or event."),
    ] = None,
    led_only: Annotated[
        bool, Field(description="Only effects whose GIF the LED marquee has (the default); false adds LCD-only ones.")
    ] = True,
    limit: Annotated[int, Field(ge=1, le=500, description="Maximum effects to return.")] = 200,
) -> EventEffectList:
    """<use_case>
    List the game event effects (shot fired, coin inserted, race won, ...) this Pixelcade setup can play as overlays.
    </use_case>

    <important_notes>
    - Play one with pixelcade_play_overlay(system='mameoutput', rom=<name>).
    - Needs pixelweb 8.0.26 or newer; on an older one, play_overlay with a GIF from list_artwork still works.
    - led_only (default) hides effects the LED marquee has no GIF for.
    </important_notes>
    """
    # ASSUMPTION PX-EFFECTS-LIST: GET /effects/list, new in pixelweb 8.0.26 with the latest LED artwork.
    try:
        data = await client().get_json(["effects", "list"])
    except PixelcadeError as exc:
        if exc.status != 404:
            raise
        raise PixelcadeError(
            "This pixelweb has no /effects/list, so it can't list game event effects: that needs pixelweb 8.0.26 "
            "or newer (update Pixelcade on the arcade). play_overlay with a GIF named in "
            "list_artwork (kind='animated') still works without it.",
            status=404,
        ) from exc
    rows = parse_event_effects(data)
    total = len(rows)
    if led_only:
        rows = [r for r in rows if r["led"]]
    if contains:
        needle = contains.strip().lower()
        rows = sorted(
            (r for r in rows if needle in r["name"].lower() or needle in (r["event"] or "").lower()),
            key=lambda r: _rank(r["name"], needle),
        )
    result = EventEffectList(total=total, matches=len(rows), effects=rows[:limit], truncated=len(rows) > limit)
    if not rows:
        what = f"names or events containing {contains.strip()!r}" if contains else "effects"
        result["note"] = (
            f"Nothing matched {what}"
            + (" among the effects with an LED GIF" if led_only else "")
            + f" (pixelweb lists {total}). "
            + ("Try another word, or " if contains else "")
            + ("set led_only=false to include LCD-only effects." if led_only and total else "omit contains to browse.")
        )
    return result


# --- The marquee -----------------------------------------------------------
System = Annotated[
    str,
    Field(
        min_length=1,
        max_length=60,
        description="Batocera system (ROM folder) name, e.g. 'mame', 'fbneo', 'snes', 'nes', 'genesis', 'n64'.",
    ),
]
Rom = Annotated[
    str,
    Field(
        min_length=1,
        max_length=200,
        description="ROM file name without its extension, e.g. 'pacman' or 'Super Mario World (USA)'.",
    ),
]
FallbackText = Annotated[
    str | None, Field(default=None, max_length=200, description="Text to scroll if there is no artwork.")
]


def _pulse_flags(pulse: str) -> Query:
    return {"follow": [], "skip": [("nostrip", None)], "off": [("clearstrip", None)]}[pulse]


@mcp.tool(title="Show a game marquee", annotations=ACT_IDEMPOTENT)
@tier("everyday")
async def pixelcade_show_game_marquee(
    system: System,
    rom: Rom,
    animation: Annotated[
        Literal["auto", "still", "animated"],
        Field(
            description="auto: animated then still if both exist; still: PNG only; animated: GIF only. "
            "If get_status says animated_marquees is false (Pixelcade's 'static PNG marquees only' "
            "setting), stills are shown instead."
        ),
    ] = "auto",
    loops: Annotated[
        int | None,
        Field(
            default=None,
            ge=1,
            le=600,
            description="Queue instead of replacing: play a GIF this many times (or show a still this many "
            "seconds), then move to the next queued item. Omit to show it now and keep it up.",
        ),
    ] = None,
    fallback_text: FallbackText = None,
    pulse: Annotated[
        Literal["follow", "skip", "off"],
        Field(description="Pulse LED strips: follow the game's theme, leave them as they are, or turn them off."),
    ] = "follow",
) -> ActionResult:
    """<use_case>
    Display a game's marquee artwork on the Pixelcade LED display.
    </use_case>

    <important_notes>
    - Replaces whatever is currently displayed unless loops is specified to queue it.
    - Frontend navigation or game launches will overwrite this display.
    - If the game has no artwork, fallback_text or the default marquee is displayed.
    </important_notes>
    """
    _throttle(marquee_bucket, "show a game's marquee")
    s = _check(cfg.path_segment, system, "system", 60)
    r = _check(cfg.path_segment, rom, "rom")
    query: list[tuple[str, str | int | None]] = []
    if animation == "still":
        query.append(("nogif", None))
    elif animation == "animated":
        query.append(("gifonly", None))
    if fallback_text:
        query.append(("t", _check(_one_line, fallback_text)))
    if loops is not None:
        # Pixelcade's docs: queued items sent from scripts carry event=FEScroll.
        query += [("l", loops), ("event", "FEScroll")]  # ASSUMPTION PX-QUEUE
    query += _pulse_flags(pulse)
    verb = f"Queued {s}/{r} for {loops}" if loops else f"Showing {s}/{r}"
    return await _show_marquee(s, r, ["arcade", "stream", s, r], query, verb)


@mcp.tool(title="Show a system marquee", annotations=ACT_IDEMPOTENT)
@tier("everyday")
async def pixelcade_show_console_marquee(system: System, fallback_text: FallbackText = None) -> ActionResult:
    """<use_case>
    Display a console or system banner marquee (e.g., 'snes', 'genesis', 'mame').
    </use_case>

    <important_notes>
    - Typically displayed when browsing the system wheel in EmulationStation.
    - If artwork is missing, optional fallback_text will scroll.
    </important_notes>
    """
    _throttle(marquee_bucket, "show a system marquee")
    s = _check(cfg.path_segment, system, "system", 60)
    query: Query = [("t", _check(_one_line, fallback_text))] if fallback_text else []
    return await _show_marquee(s, None, ["console", "stream", s], query, f"Showing the {s} system marquee")


async def _restore_frontend() -> ActionResult:
    """show_current_game without the rate limit, so clear_queue can restore the marquee as part of its one action."""
    cur = await _current()
    # Shown after our last marquee means the frontend (or the screensaver) moved on: use that.
    newer = cur is not None and _key(cur["system"], cur["rom"]) != _marquees.ours
    target: CurrentGame | None = cur if newer else _marquees.frontend
    if target is None:
        if cur is None:
            raise PixelcadeError(
                "Nothing has been shown in the frontend since pixelweb started, so there is nothing to restore. "
                "show_default_marquee shows the default marquee instead."
            )
        raise PixelcadeError(
            "The last marquee was one this server showed, and the frontend hasn't shown one since this server "
            "started, so its game isn't known. Scrolling in the frontend puts its marquee back; or use "
            "show_default_marquee."
        )
    system, rom = target["system"], target["rom"]
    if rom:
        result = await _send(["arcade", "stream", system, rom], [], f"Showing {system}/{rom}")
    else:
        result = await _send(["console", "stream", system], [], f"Showing the {system} system marquee")
    if result["outcome"] == "done":
        _marquees.ours = None  # what's showing is the frontend's again
    return result


@mcp.tool(title="Restore the frontend's marquee", annotations=ACT_IDEMPOTENT)
@tier("everyday")
async def pixelcade_show_current_game() -> ActionResult:
    """<use_case>
    Restore the marquee artwork corresponding to the game or system currently selected in the frontend.
    </use_case>

    <important_notes>
    - Useful after displaying temporary custom text or alerts to return the marquee to cabinet context.
    - If attract mode or screensaver was active, restores the last game known before screensaver.
    </important_notes>
    """
    _throttle(marquee_bucket, "restore the frontend's marquee")
    return await _restore_frontend()


@mcp.tool(title="Clear queue", annotations=ACT_IDEMPOTENT)
@tier("everyday")
async def pixelcade_clear_queue(
    restore_current: Annotated[
        bool,
        Field(
            description="Afterwards, put back the frontend's marquee (the default). False leaves the marquee "
            "as the queue clear left it."
        ),
    ] = True,
) -> ActionResult:
    """<use_case>
    Clear the marquee queue: stop queued items that are playing and drop pending queue items.
    </use_case>

    <important_notes>
    - Uses attract stop command, so also halts active widgets or attract-mode locks.
    - If restore_current is True (default), restores the frontend's active game/system marquee.
    </important_notes>
    """
    _throttle(marquee_bucket, "clear the queue")
    first = await _send(["attract", "stop"], [], "Cleared the queue")
    if not restore_current:
        return first
    try:
        second = await _restore_frontend()
    except PixelcadeError as exc:
        return ActionResult(
            pixelcade=first["pixelcade"],
            outcome=first["outcome"],
            detail=first["detail"],
            sent=first["sent"],
            warnings=first["warnings"] + [str(exc)],
        )
    return ActionResult(
        pixelcade=first["pixelcade"],
        outcome=first["outcome"],
        detail=f"{first['detail']}; {second['detail']}",
        sent=first["sent"] + second["sent"],
        warnings=first["warnings"] + second["warnings"],
    )


@mcp.tool(title="Show the default marquee", annotations=ACT_IDEMPOTENT)
@tier("everyday")
async def pixelcade_show_default_marquee() -> ActionResult:
    """<use_case>
    Display the Pixelcade default marquee artwork (fallback artwork).
    </use_case>

    <important_notes>
    - Requires pixelweb version 8.0.14 or later.
    - Used when no game is active or to clear custom text.
    </important_notes>
    """
    _throttle(marquee_bucket, "show the default marquee")
    try:
        return await _send(["defaultmarquee"], [], "Showing the default marquee")
    except PixelcadeError as exc:
        if exc.status != 404:
            raise
        since = ".".join(map(str, DEFAULT_MARQUEE_SINCE))
        raise PixelcadeError(
            f"This pixelweb has no /defaultmarquee; it's new in Pixelcade {since}. Updating Pixelcade on the "
            "arcade adds it; until then, show_console_marquee or show_text can stand in.",
            status=404,
        ) from exc


def _one_line(text: str) -> str:
    if cfg.CONTROL_CHARS.search(text):
        raise cfg.InvalidValue("Text can't contain control characters.")
    return text.strip()


# ASSUMPTION PX-TEXT: line breaks are the literal two characters \\n.
def _marquee_text(text: str) -> str:
    """Real newlines -> the literal two characters backslash-n, which is how pixelweb takes line breaks."""
    lines = text.replace("\r\n", "\n").split("\n")
    return "\\n".join(_one_line(line) for line in lines)


Color = Annotated[
    str | None,
    Field(
        default=None,
        max_length=7,
        description="A color name (red, blue, cyan, gray, darkgray, green, lightgray, magenta, orange, yellow, "
        "pink, white) or 6-digit hex like 'ff6d00'.",
    ),
]


@mcp.tool(title="Show text on the marquee", annotations=ACT_IDEMPOTENT)
@tier("everyday")
async def pixelcade_show_text(
    text: Annotated[
        str, Field(min_length=1, max_length=500, description="The message. Use newlines with lines=2 or 4.")
    ],
    color: Color = None,
    speed: Annotated[
        int | None, Field(default=None, ge=1, le=150, description="Scroll speed, 1-150; lower is faster.")
    ] = None,
    loops: Annotated[
        int | None,
        Field(
            default=None,
            ge=-1,
            le=100,
            description="Show it this many times (queued behind anything already queued), then the marquee goes "
            "blank; -1 keeps it up until something else is shown. Omit to show it now, once.",
        ),
    ] = None,
    scroll: Annotated[
        Literal["auto", "scroll", "fixed"],
        Field(description="auto: scroll only if it doesn't fit; scroll: always; fixed: never (auto-sized)."),
    ] = "auto",
    lines: Annotated[Literal[1, 2, 4], Field(description="Text rows; 2 or 4 use smaller built-in fonts.")] = 1,
    blink_ms: Annotated[
        int | None,
        Field(default=None, ge=100, le=5000, description="Blink interval in ms. Only for 9 characters or fewer."),
    ] = None,
    left_justify: bool = False,
) -> ActionResult:
    """<use_case>
    Display custom text messages (scrolling or static) on the LED marquee.
    </use_case>

    <important_notes>
    - Supports multi-line layouts (lines=2 or lines=4) using newlines.
    - blink_ms is only supported for text of 9 characters or fewer.
    - loops=-1 holds the text on screen until the next command is sent.
    </important_notes>
    """
    # Once for the whole call: with loops=-1, _hold sends twice, but that is still one action (one token).
    _throttle(marquee_bucket, "show text on the marquee")
    t = _check(_marquee_text, text)
    if not t.replace("\\n", "").strip():
        raise PixelcadeError("The text is blank.")
    if blink_ms is not None and len(t) > 9:
        raise PixelcadeError("Blinking only works for text of 9 characters or fewer (text that doesn't scroll).")
    query: list[tuple[str, str | int | None]] = [("t", t)]
    if color:
        query.append(("c", _check(cfg.text_color, color)))
    if speed is not None:
        query.append(("s", speed))
    if loops is not None and loops != -1:
        query.append(("l", loops))
    if scroll != "auto":
        query.append(("scroll", "true" if scroll == "scroll" else "false"))
    if lines != 1:
        query.append(("lines", lines))
    if blink_ms is not None:
        query.append(("blink", blink_ms))
    if left_justify:
        query.append(("left", "true"))
    if loops == -1:
        return await _hold(["text"], query, "Showing the text until something else is shown")
    return await _send(["text"], query, "Showing the text")


# ASSUMPTION PX-HOLD: on 8.0.17, l=-1 (documented as "infinite until next command") showed text once and
# went blank. What holds is l=99999, but any l= joins the queue, so behind the frontend's own l=99999 game
# marquee it would never play. So: a plain call first (interrupts and clears the queue), then the same
# with l=99999 to hold it. On hardware the pair showed at once, with no gap between them.
HOLD_LOOPS = 99999


async def _hold(segments: list[str], query: Query, detail: str) -> ActionResult:
    first = await _send(segments, query, detail)
    second = await _send(segments, [*query, ("l", HOLD_LOOPS)], detail)
    return ActionResult(
        pixelcade=second["pixelcade"],
        outcome=second["outcome"],
        detail=second["detail"],
        sent=first["sent"] + second["sent"],
        warnings=first["warnings"] + second["warnings"],
    )


@mcp.tool(title="Play an animation", annotations=ACT)
@tier("everyday")
async def pixelcade_play_animation(
    name: Annotated[
        str, Field(min_length=1, max_length=100, description="An animation name from list_artwork folder='animations'.")
    ],
    loops: Annotated[
        int | None,
        Field(default=None, ge=1, le=50, description="Queue it and play this many times; omit to play now."),
    ] = None,
) -> ActionResult:
    """<use_case>
    Play a built-in Pixelcade animation sequence on the marquee.
    </use_case>

    <important_notes>
    - Animation names can be discovered via pixelcade_list_artwork(folder='animations').
    - loops sets how many times the animation plays before completing.
    </important_notes>
    """
    _throttle(marquee_bucket, "play an animation")
    n = _check(cfg.path_segment, name, "animation name", 100)
    query: Query = [("l", loops)] if loops else []
    return await _send(["animations", "stream", n], query, f"Playing animation {n}")


@mcp.tool(title="Play an overlay animation", annotations=ACT)
@tier("everyday")
async def pixelcade_play_overlay(
    system: System,
    rom: Rom,
    return_after: Annotated[
        Annotated[int, Field(ge=1, le=60)] | Literal["stay"] | None,
        Field(
            description="Omit: play the GIF once, then the marquee goes back to the current game by itself. "
            "A number of seconds (1-60): go back after that long, even mid-GIF. 'stay': don't ask for the "
            "marquee back; it is left blank."
        ),
    ] = None,
) -> ActionResult:
    """<use_case>
    Play a GIF once over the LED marquee, then hand the marquee back to the current game without a second call.
    </use_case>

    <important_notes>
    - Needs a GIF: rom must have an animated version (list_artwork kind='animated'). With no GIF (a missing
      game, or a PNG only) pixelweb answers OK and nothing plays, so outcome 'done' can't confirm it played.
    - system='mameoutput' with an effect name from pixelcade_list_event_effects plays a game event effect
      (needs pixelweb 8.0.26 or newer).
    - A second overlay replaces the first at once. It plays even while a widget is locked, and afterwards
      the marquee goes back to that widget rather than the game.
    - LED only; LCD options (color, lcd, coalesce) are never sent.
    </important_notes>
    """
    _throttle(marquee_bucket, "play an overlay")
    s = _check(cfg.path_segment, system, "system", 60)
    r = _check(cfg.path_segment, rom, "rom")
    # ASSUMPTION PX-OVERLAY: ?return goes back to the current game once the GIF has played, ?return=N after
    # N seconds. Not touched: server._Marquees (/currentgame doesn't move for an overlay).
    query: Query
    if return_after is None:
        query, then = [("return", None)], "then the marquee goes back to the current game"
    elif return_after == "stay":
        query, then = [], "and it is not asked to hand the marquee back"
    else:
        query, then = (
            [("return", return_after)],
            f"then the marquee goes back to the current game after {return_after}s",
        )
    try:
        return await _send(["animation", "overlay", s, r], query, f"Playing the overlay {s}/{r}, {then}")
    except PixelcadeError as exc:
        if exc.status != 404:
            raise
        # pixelweb 8.2.0 answers a missing GIF with 200 (PX-OVERLAY), so a 404 is a pixelweb without the
        # endpoint, or one that does answer 404 for a missing GIF. Say both.
        hint = (
            "game event effects need pixelweb 8.0.26 or newer and the latest LED artwork; "
            "list_event_effects shows which this setup can play."
            if s.lower() == "mameoutput"
            else f"overlays play GIFs only, and list_artwork folder={s!r} kind='animated' shows which exist."
        )
        raise PixelcadeError(
            f"pixelweb answered 404 for the overlay {s}/{r}: there may be no GIF by that name, or this pixelweb "
            f"may be too old for overlays. Note that {hint}",
            status=404,
        ) from exc


@mcp.tool(title="Show a widget", annotations=ACT_IDEMPOTENT)
@tier("everyday")
async def pixelcade_show_widget(
    widget: Annotated[
        Literal["clock", "weather", "stocks", "sports", "attract"],
        Field(description="attract runs the user's Pixelcade attract-mode playlist."),
    ],
    clock_style: Annotated[ClockStyle, Field(description="For clock: 'digital' or an arcade theme.")] = "digital",
    twelve_hour: Annotated[bool, Field(description="For clock: 12-hour format.")] = True,
    location: Annotated[
        str | None,
        Field(
            default=None,
            max_length=80,
            description="For weather: ZIP code or 'City,Country'. Omit for the location saved in Pixelcade.",
        ),
    ] = None,
    tickers: Annotated[
        str | None, Field(default=None, max_length=200, description="For stocks: comma-separated, e.g. 'AAPL,BTC-USD'.")
    ] = None,
    league: Annotated[SportsLeague | None, Field(description="For sports: omit for all leagues.")] = None,
    teams: Annotated[
        str | None,
        Field(default=None, max_length=200, description="For sports: comma-separated team codes, e.g. 'SF,GB'."),
    ] = None,
    lock: Annotated[
        bool,
        Field(
            description="Lock it in place until stop_widgets (or a game launch): frontend scrolling and other "
            "marquee calls, this server's included, are ignored meanwhile."
        ),
    ] = False,
) -> ActionResult:
    """<use_case>
    Display a live widget on the marquee (arcade-themed clock, weather, stock ticker, sports scores, attract mode).
    </use_case>

    <important_notes>
    - Widgets run continuously until replaced or stopped via pixelcade_stop_widgets.
    - lock=True prevents frontend scrolling from interrupting the widget until stopped.
    </important_notes>
    """
    _throttle(widget_bucket, "show a widget")
    extras = {"location": location, "tickers": tickers, "league": league, "teams": teams}
    allowed = {"weather": {"location"}, "stocks": {"tickers"}, "sports": {"league", "teams"}}.get(widget, set())
    stray = sorted(k for k, v in extras.items() if v is not None and k not in allowed)
    if stray:
        raise PixelcadeError(f"{', '.join(stray)} doesn't apply to the {widget} widget.")

    # ASSUMPTION PX-WIDGETS
    query: list[tuple[str, str | int | None]] = [("nointerrupt", None)] if lock else []
    path: list[str] = [widget]
    if widget == "clock":
        if clock_style != "digital":
            query.append(("clockType", clock_style))
        query.append(("12h", "true" if twelve_hour else "false"))
    elif widget == "weather" and location:
        query.append(("location", _check(_one_line, location)))
    elif widget == "stocks" and tickers:
        query.append(("tickers", _check(cfg.tickers, tickers)))
    elif widget == "sports":
        if league:
            path.append(league)
        if teams:
            query.append(("teams", _check(cfg.teams, teams)))
    result = await _send(path, query, f"Showing the {widget} widget")
    if lock:
        # ASSUMPTION PX-ATTRACT-LOCK
        result["warnings"].append("The marquee is locked: other marquee calls change nothing until stop_widgets.")
    return result


@mcp.tool(title="Stop widgets", annotations=ACT_IDEMPOTENT)
@tier("everyday")
async def pixelcade_stop_widgets() -> ActionResult:
    """<use_case>
    Stop any running widget or attract-mode loop and restore normal arcade operation.
    </use_case>

    <important_notes>
    - Also clears the attract-mode lock set during screensavers or locked widgets.
    - Call this first if marquee commands appear to be ignored.
    </important_notes>
    """
    _throttle(widget_bucket, "stop widgets")
    return await _send(["attract", "stop"], [], "Stopped widgets")


@mcp.tool(title="Blank the marquee", annotations=ACT_IDEMPOTENT)
@tier("power-off")
async def pixelcade_blank_display() -> ActionResult:
    """<use_case>
    Turn the LED marquee display black.
    </use_case>

    <important_notes>
    - The display remains powered on in standby; next command will render immediately.
    - Does not affect Pulse LED strips (use pixelcade_pulse_clear for lighting).
    </important_notes>
    """
    _throttle(marquee_bucket, "blank the marquee")
    return await _show_marquee("black", "dummy", ["arcade", "stream", "black", "dummy"], [], "The marquee is blank")


# --- Pulse LED strips, rings and matrices ------------------------------------
Zone = Annotated[
    str,
    Field(
        min_length=1,
        max_length=20,
        description="A zone name (left_strip, right_strip, left_speaker_ring, right_speaker_ring, center_matrix, "
        "left_matrix, right_matrix) or a zone number 0-35.",
    ),
]


# Zones one pulse_effect call may name (zone plus also_zones). 36 exist; a handful covers "both sides" and
# keeps one tool call from lighting the whole cabinet.
MAX_BATCH_ZONES = 6


# ASSUMPTION PX-POWER: why there's a cap at all (and thermal protection can't be read back, so it stays a margin).
def _within_cap(value: int, what: str) -> None:
    cap = client().settings.pulse_max_brightness
    if value > cap:
        raise PixelcadeError(
            f"{what} {value} is above this server's limit of {cap}, which protects the V2 board from powering "
            "too many LEDs. The user can raise it with PIXELCADE_PULSE_MAX_BRIGHTNESS once the strips have their "
            "own 5V supply."
        )


@mcp.tool(title="Run a Pulse effect", annotations=ACT)
@tier("everyday")
async def pixelcade_pulse_effect(
    zone: Zone,
    effect: Annotated[
        str, Field(min_length=1, max_length=80, description="Effect name from list_pulse_effects, e.g. 'rainbow'.")
    ],
    color: Color = None,
    color2: Color = None,
    speed: Annotated[int | None, Field(default=None, ge=1, le=255, description="Effect speed 1-255.")] = None,
    intensity: Annotated[
        int | None, Field(default=None, ge=0, le=255, description="Effect brightness 0-255 (capped by the server).")
    ] = None,
    loops: Annotated[int | None, Field(default=None, ge=0, le=100, description="0 repeats forever.")] = None,
    duration_s: Annotated[int | None, Field(default=None, ge=1, le=3600, description="Stop after this long.")] = None,
    reverse: bool = False,
    also_zones: Annotated[
        list[Zone] | None,
        Field(
            default=None,
            max_length=MAX_BATCH_ZONES - 1,
            description="More zones to run the same effect on, started together in one request "
            f"(at most {MAX_BATCH_ZONES} zones in all, counting zone). No color2 with more than one zone.",
        ),
    ] = None,
) -> ActionResult:
    """<use_case>
    Run a dynamic lighting effect on a designated Pixelcade Pulse zone (strips, speaker rings, matrices),
    or on several zones at once so they start in step (zone plus also_zones).
    </use_case>

    <important_notes>
    - Rate limited to protect power supply and thermal dissipation; several zones in one call cost one token.
    - Intensity is capped by the server's pulse_max_brightness setting, in every zone.
    - Discover valid effect names with pixelcade_list_pulse_effects.
    - color2 only works on a single zone; the combined (multi-zone) request has no secondary color.
    </important_notes>
    """
    _throttle(pulse_bucket, "run a Pulse effect")
    zones = [_check(cfg.zone_id, z) for z in [zone, *(also_zones or [])]]
    if len(set(zones)) != len(zones):
        dupes = sorted({z for z in zones if zones.count(z) > 1})
        raise PixelcadeError(f"Zone listed more than once: {', '.join(dupes)}. Name each zone once.")
    e = _check(cfg.effect_name, effect)
    if len(zones) > 1 and color2:
        raise PixelcadeError(
            "color2 only works on one zone at a time: pixelweb's combined request documents no secondary color. "
            "Drop color2, or call this tool once per zone."
        )
    query: list[tuple[str, str | int | None]] = []
    for prefix, value in (("", color), ("2", color2)):
        if value:
            r, g, b = _check(cfg.rgb, value)
            query += [(f"r{prefix}", r), (f"g{prefix}", g), (f"b{prefix}", b)]
    if speed is not None:
        query.append(("speed", speed))
    if intensity is not None:
        _within_cap(intensity, "Intensity")
        query.append(("intensity", intensity))
    if loops is not None:
        query.append(("loops", loops))
    if duration_s is not None:
        query.append(("duration", duration_s))
    if reverse:
        query.append(("reverse", "true"))
    if len(zones) == 1:
        return await _send(["ledstrip", "zone", zones[0], "effect", e], query, f"Running {e} on {zones[0]}")
    # ASSUMPTION PX-BATCH: one request starts the effect on every listed zone. zones= and effect= are query
    # values here (the single-zone form has them in the path); both were validated above, and build_path
    # percent-encodes the joined list the way it does the stocks tickers, commas included.
    batch: list[tuple[str, str | int | None]] = [("zones", ",".join(zones)), ("effect", e), *query]
    return await _send(["ledstrip", "batch", "simple"], batch, f"Running {e} on {', '.join(zones)}")


@mcp.tool(title="Fill a Pulse zone with a color", annotations=ACT_IDEMPOTENT)
@tier("everyday")
async def pixelcade_pulse_fill(
    zone: Zone,
    color: Annotated[str, Field(min_length=3, max_length=9, description="A color name or 6-digit hex.")],
) -> ActionResult:
    """<use_case>
    Set all LEDs in a designated Pulse zone to a solid static color.
    </use_case>

    <important_notes>
    - Stops any animated effect currently active in that zone.
    - Rate limited to protect power supply from high-draw current surges.
    </important_notes>
    """
    _throttle(pulse_bucket, "fill a Pulse zone")
    z = _check(cfg.zone_id, zone)
    r, g, b = _check(cfg.rgb, color)
    return await _send(["ledstrip", "zone", z, "flood"], [("r", r), ("g", g), ("b", b)], f"Filled {z}")


@mcp.tool(title="Turn Pulse LEDs off", annotations=ACT_IDEMPOTENT)
@tier("power-off")
async def pixelcade_pulse_clear(
    zone: Annotated[str | None, Field(default=None, max_length=20, description="One zone; omit for all LEDs.")] = None,
) -> ActionResult:
    """<use_case>
    Turn off Pulse LEDs and stop active lighting effects in one zone or across all zones.
    </use_case>

    <important_notes>
    - Omit zone parameter to turn off all Pulse lighting strips, rings, and matrices simultaneously.
    - To end an effect but leave the LEDs lit, use pixelcade_pulse_stop instead; this tool always turns them off.
    </important_notes>
    """
    _throttle(pulse_bucket, "turn off Pulse LEDs")
    if zone is None:
        return await _send(["ledstrip", "clear"], [], "All Pulse LEDs are off")
    z = _check(cfg.zone_id, zone)
    # ASSUMPTION PX-ZONES: the documented "clear and stop effects on a specific zone"; the shorter
    # /ledstrip/<zone>/clear is the other documented form and is no longer sent.
    return await _send(["ledstrip", "zone", z, "clear"], [], f"{z} is off")


@mcp.tool(title="Stop a Pulse effect", annotations=ACT_IDEMPOTENT)
@tier("power-off")
async def pixelcade_pulse_stop(
    zone: Annotated[str | None, Field(default=None, max_length=20, description="One zone; omit for all zones.")] = None,
) -> ActionResult:
    """<use_case>
    End the running effect in one Pulse zone, or in all zones, without turning the zone off.
    </use_case>

    <important_notes>
    - Omit zone parameter to stop effects in every zone.
    - This is not pixelcade_pulse_clear: clear also turns the LEDs off, stop only ends the animation. What the
      LEDs show afterwards (frozen on the last frame, or something else) isn't documented.
    - To fill a zone with a solid color instead, use pixelcade_pulse_fill.
    </important_notes>
    """
    _throttle(pulse_bucket, "stop a Pulse effect")
    # ASSUMPTION PX-ZONE-STOP: "all" is a constant chosen here, never a value passed through; zone_id
    # refuses "all" (it isn't a zone name), so a caller can't smuggle it in as a zone either.
    z = "all" if zone is None else _check(cfg.zone_id, zone)
    return await _send(["ledstrip", "zone", z, "stop"], [], f"Stopped effects on {'all zones' if zone is None else z}")


@mcp.tool(title="Set Pulse brightness", annotations=ACT_IDEMPOTENT)
@tier("everyday")
async def pixelcade_set_pulse_brightness(
    level: Annotated[int, Field(ge=0, le=255, description="0-255, limited by the server's cap (see get_status).")],
) -> ActionResult:
    """<use_case>
    Set the global brightness level for all Pixelcade Pulse LEDs.
    </use_case>

    <important_notes>
    - Level must not exceed pulse_max_brightness (default 128) to protect hardware power rails.
    - Rate limited to protect power supplies against rapid power cycling.
    </important_notes>
    """
    _throttle(pulse_bucket, "set Pulse brightness")
    _within_cap(level, "Brightness")
    return await _send(["ledstrip", "brightness", str(level)], [], f"Pulse brightness set to {level}")


# Every tool is registered by now: shorten what tools/list sends (see tools.py).
trim_tools(mcp)


# Shorthand aliases for backwards compatibility and tests
get_status = pixelcade_get_status
list_artwork = pixelcade_list_artwork
list_event_effects = pixelcade_list_event_effects
list_pulse_effects = pixelcade_list_pulse_effects
show_game_marquee = pixelcade_show_game_marquee
show_console_marquee = pixelcade_show_console_marquee
show_current_game = pixelcade_show_current_game
clear_queue = pixelcade_clear_queue
show_default_marquee = pixelcade_show_default_marquee
show_text = pixelcade_show_text
play_animation = pixelcade_play_animation
play_overlay = pixelcade_play_overlay
show_widget = pixelcade_show_widget
stop_widgets = pixelcade_stop_widgets
blank_display = pixelcade_blank_display
pulse_effect = pixelcade_pulse_effect
pulse_fill = pixelcade_pulse_fill
pulse_clear = pixelcade_pulse_clear
pulse_stop = pixelcade_pulse_stop
set_pulse_brightness = pixelcade_set_pulse_brightness
