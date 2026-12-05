"""A wire-level fake pixelweb: Pixelcade's HTTP listener, over real HTTP.

Used by the tests and by ``mcp-server-pixelcade simulate``. It answers the
endpoints the server uses the way the documentation and Batocera's hook scripts
say pixelweb does, each behavior tagged with its assumption (assumptions.py):

  - every control is a GET; flags are bare query words (PX-GET-API)
  - ``/info`` reports a V2 LED marquee with Pulse strips (PX-INFO)
  - ``/currentgame`` answers ``mame%digdug``, as pixelweb 8.0.17 does, and follows every
    /arcade/stream and /console/stream (``snes%``), whoever sends it, even while locked (PX-CURRENTGAME)
  - the documented /arcade/list, /still/list and /animations/list answer 404, as on 8.0.17 (PX-LISTS)
  - ``POST /api/images/list`` {"name": <folder>} lists a folder's files; a missing folder answers 400,
    an empty name ``null`` (PX-IMAGES-LIST)
  - other controls answer 200 with an empty body (``/defaultmarquee``: ``{"status": "ok"}``; ``/attract/stop``:
    ``{"status": "stopped", "stopped": ["widgets"]}``, as on 8.2.0), unknown paths 404 "404 page not found",
    as on 8.0.17 (PX-REPLIES)
  - both documented zone clears are accepted and recorded in ``cleared``: ``/ledstrip/zone/<z>/clear``
    and ``/ledstrip/<z>/clear``, as is ``/ledstrip/clear`` for all zones (PX-ZONES)
  - ``/ledstrip/zone/<z>/stop`` (``all`` for every zone) is accepted and recorded in ``stopped``; what the
    LEDs show afterwards isn't modeled, because it isn't documented (PX-ZONE-STOP)
  - ``/ledstrip/batch/simple?zones=a,b&effect=<e>`` needs both and is recorded, decoded, in ``batches`` (PX-BATCH)
  - ``/ledstrip/brightness/<n>`` changes what ``/ledstrip/getbrightness`` reports (PX-BRIGHTNESS);
    ``hang`` makes a path never answer, as getbrightness does with no strips connected
  - ``?nointerrupt`` locks the marquee until ``/attract/stop``: other display calls answer 200 but
    change nothing, and Pulse calls aren't locked (PX-ATTRACT-LOCK). ``screensaver()`` does what
    Pixelcade's Batocera screensaver-start hook does.
  - ``/animation/overlay/<console>/<rom>`` plays a GIF over the marquee (recorded in ``overlays``) without
    touching ``showing``, ``current_game`` or the lock; with no GIF (a missing game, a PNG only) it answers
    200 and empty and plays nothing, as 8.2.0 did. ``mameoutput`` plays an effect from ``effects``;
    ``/effects/list`` lists them, ``event`` on some rows only (PX-OVERLAY, PX-EFFECTS-LIST). Route
    ``/effects/list`` to 404 for a pixelweb older than 8.0.26, or an overlay to 404 for one without overlays.
  - ``/defaultmarquee`` exists, as in pixelweb 8.0.14+ (PX-DEFAULT-MARQUEE); route it to 404 for an older one

``showing`` is the display call the marquee is showing now (None after a stop), which is
how tests tell an ignored call from one that took effect.

It records each request's *raw* path, percent-encoding and all, because the
encoding is what pixelweb is most sensitive to. ``routes`` overrides any path's
answer; ``slow_s`` and ``drop`` simulate a busy or failing listener. Standard
library only, with threads, so it runs under any event loop or none.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote

INFO: dict[str, Any] = {
    "name": "Simulated Pixelcade",
    "type": "LED",
    "hostname": "batocera",
    "firmwareVersion": "PDXR0023",
    "hardwareID": "PIXL0020",
    "v2board": True,
    "softwareVersion": "8.0.17-sim",
    "noAnimatedMarquees": False,
    "resolution": "128x32",
    "bindPort": 8080,
    "hasLEDStripSupport": True,
    "ledStrip": True,
    "ledStripBrightness": 12,
    "ledStripNumPixels": 90,
}

CONTROL_PREFIXES = (
    "/arcade/stream/",
    "/console/stream/",
    "/text",
    "/animations/stream/",
    "/clock",
    "/weather",
    "/stocks",
    "/sports",
    "/attract",
    "/defaultmarquee",
    "/ledstrip/",
)
STOPS = ("/attract/stop", "/widgets/stop")
# ASSUMPTION PX-IMAGES-LIST: what /userdata/system/pixelcade/<folder> holds, as /api/images/list sees it.
# Mirrors what the real one showed: PNG and GIF side by side, full titles next to MAME names, _<n> variants.
ROOT = "/userdata/system/pixelcade"
FOLDERS: dict[str, list[str]] = {
    "mame": ["pacman.png", "pacman.gif", "mspacman.png", "galaga.png", "Galaga (Midway, Set 1).png", "digdug.png",
             "digdug.gif", "digdug1.png", "dkong.png", "sf2.png", "1942.png", "pacland.png", "pacland_2.png"],
    "snes": ["Super Mario World (USA).png", "Super Mario World 2 - Yoshi's Island (USA) (Rev 1).png"],
    "console": ["mame.png", "snes.png", "nes.png", "- Arcade.png"],
    "animations": ["0rain.png", "explosion.png", "fireworks.png", "pacghosts.png"],
    "user": ["custom-logo.gif"],
}  # fmt: skip
# ASSUMPTION PX-EFFECTS-LIST: game event effects (name, led, lcd, and event on some rows only). generic_shot
# and 1942_explosion are as pixelweb 8.2.0 listed them; the rest are made up for tests. One is LCD-only, to
# exercise the led filter.
EFFECTS: list[dict[str, Any]] = [
    {"name": "1942_explosion", "led": True, "lcd": False},
    {"name": "generic_shot", "led": True, "lcd": True, "event": "shot fired"},
    {"name": "startup_coin1", "led": True, "lcd": True, "event": "coin inserted"},
    {"name": "racing_winner", "led": True, "lcd": False, "event": "race won"},
    {"name": "lcd_only_demo", "led": False, "lcd": True, "event": "demo"},
]
# ASSUMPTION PX-LISTS: the documented list endpoints. pixelweb 8.0.17 answers 404 to all three.
REMOVED_LISTS = ("/arcade/list", "/still/list", "/animations/list")


_NOT_A_CLEAR: Any = object()


def _clear_zone(path: str) -> str | None | Any:
    """The zone a Pulse clear path names (None: all zones), or _NOT_A_CLEAR for any other path (PX-ZONES)."""
    parts = [unquote(x) for x in path.split("/")[1:]]
    if parts == ["ledstrip", "clear"]:
        return None
    if len(parts) == 4 and parts[:2] == ["ledstrip", "zone"] and parts[3] == "clear":
        return parts[2]
    if len(parts) == 3 and parts[0] == "ledstrip" and parts[2] == "clear" and parts[1] not in ("zone", "brightness"):
        return parts[1]
    return _NOT_A_CLEAR


def _stop_zone(path: str) -> str | None:
    """The zone (or "all") a Pulse stop path names, or None for any other path (PX-ZONE-STOP)."""
    parts = [unquote(x) for x in path.split("/")[1:]]
    if len(parts) == 4 and parts[:2] == ["ledstrip", "zone"] and parts[3] == "stop":
        return parts[2]
    return None


class _QuietHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        pass  # the drop fault closes sockets mid-request on purpose


class FakePixelweb:
    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        self.info = dict(INFO)
        self.current_game = "mame%digdug"
        self.brightness = 64
        self.routes: dict[str, tuple[int, str]] = {}  # raw path (no query) -> (status, body)
        self.slow_s = 0.0
        self.hang: set[str] = set()  # raw paths (no query) that never answer, e.g. Pulse with no strips
        self.drop = False
        self.requests: list[str] = []
        self.cleared: list[str | None] = []  # zone of each clear (None: all zones), whichever form was sent
        self.stopped: list[str] = []  # zone of each effect stop ("all" for every zone)
        self.batches: list[dict[str, str]] = []  # decoded query of each /ledstrip/batch/simple (PX-BATCH)
        self.posts: list[tuple[str, str]] = []  # (raw path, body) of each POST
        self.folders = {k: list(v) for k, v in FOLDERS.items()}
        self.effects = [dict(e) for e in EFFECTS]
        self.overlays: list[str] = []  # raw paths of the overlays played (PX-OVERLAY)
        self.showing: str | None = None
        self.locked = False
        self.on_request: Callable[[str], None] | None = None  # simulate prints what the marquee shows
        self._lock = threading.Lock()
        self._http = _QuietHTTPServer((host, port), self._handler())
        self.host = host

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self._http.server_address[1]}"

    @property
    def last(self) -> str:
        return self.requests[-1]

    def start(self) -> FakePixelweb:
        threading.Thread(target=self._http.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        return self

    def stop(self) -> None:
        self._http.shutdown()
        self._http.server_close()

    def __enter__(self) -> FakePixelweb:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

    def screensaver(self) -> None:
        """What Pixelcade's Batocera screensaver-start hook does: GET /attract?nointerrupt."""
        self.handle("/attract?nointerrupt")

    def _display(self, raw: str, path: str) -> None:
        """Track what the marquee shows, honoring the attract lock (PX-ATTRACT-LOCK)."""
        if path.startswith("/ledstrip/"):
            return
        if path in STOPS:
            self.showing, self.locked = None, False
        elif not self.locked:
            self.showing = raw
            self.locked = "nointerrupt" in raw.partition("?")[2].split("&")

    def handle(self, raw: str) -> tuple[int, str, str]:
        """(status, content type, body) for one GET, as pixelweb answers it."""
        with self._lock:
            self.requests.append(raw)
        if self.on_request:
            self.on_request(raw)
        path = raw.split("?", 1)[0]
        if path in self.routes:
            status, body = self.routes[path]
            return status, "text/plain", body
        if path == "/info":
            return 200, "application/json", json.dumps({**self.info, "ledStripBrightness": self.brightness})
        if path == "/currentgame":
            return 200, "text/plain", self.current_game
        if path == "/ledstrip/getbrightness":
            pct = round(self.brightness * 100 / 255)
            return (
                200,
                "application/json",
                json.dumps({"brightness": self.brightness, "percentage": pct, "success": True}),
            )
        zone = _clear_zone(path)
        if zone != _NOT_A_CLEAR:
            # ASSUMPTION PX-ZONES: pixelweb's reference documents both /ledstrip/zone/<z>/clear and
            # /ledstrip/<z>/clear; the fake accepts either and records which zone was cleared.
            with self._lock:
                self.cleared.append(zone)
            return 200, "text/plain", ""
        stopped = _stop_zone(path)
        if stopped is not None:
            # ASSUMPTION PX-ZONE-STOP: the reference documents /ledstrip/zone/<id or name or all>/stop;
            # the fake answers 200 and records it. It doesn't say what the LEDs show afterwards, so neither
            # does the fake (there is no LED state in it).
            with self._lock:
                self.stopped.append(stopped)
            return 200, "text/plain", ""
        if path == "/ledstrip/batch/simple":
            # ASSUMPTION PX-BATCH: zones= (comma-separated names or ids) and effect= are required. The reply
            # is undocumented; the fake answers 200 with an empty body, like the other Pulse controls, and
            # records the decoded query. It splits zones= after decoding, so %2C and a literal comma both work.
            query = parse_qs(raw.partition("?")[2], keep_blank_values=True)
            got = {k: v[0] for k, v in query.items()}
            if not got.get("zones") or not got.get("effect"):
                return 400, "text/plain", "zones and effect are required"
            with self._lock:
                self.batches.append(got)
            return 200, "text/plain", ""
        if path.startswith("/ledstrip/brightness/"):
            try:
                self.brightness = max(0, min(255, int(unquote(path.rsplit("/", 1)[-1]))))
            except ValueError:
                return 400, "text/plain", "bad brightness"
            return 200, "text/plain", "OK"
        if path == "/effects/list":
            # ASSUMPTION PX-EFFECTS-LIST
            listed = [{**e, "play": f"/animation/overlay/mameoutput/{e['name']}"} for e in self.effects]
            reply = {"count": len(listed), "lcdListed": True, "effects": listed}
            return 200, "application/json", json.dumps(reply)
        if path.startswith("/animation/overlay/"):
            # ASSUMPTION PX-OVERLAY: plays once over the marquee, through the lock, without moving
            # /currentgame. No GIF (missing, or a PNG only) answers 200 and empty and plays nothing.
            parts = [unquote(x) for x in path.split("/")[3:]]
            if len(parts) != 2:
                return 404, "text/plain", "404 page not found"
            console, rom = parts
            if console == "mameoutput":
                found = any(e["name"] == rom and e["led"] for e in self.effects)
            else:
                found = f"{rom}.gif" in self.folders.get(console, [])
            if not found:
                return 200, "text/plain", ""
            self.overlays.append(raw)
            return 200, "text/plain", ""
        if path.startswith(CONTROL_PREFIXES) or path == "/widgets/stop":
            with self._lock:
                # ASSUMPTION PX-CURRENTGAME: game and system marquees, from anyone, set it; text and
                # animations don't. Seen updating during the screensaver, so the lock doesn't stop it.
                parts = [unquote(x) for x in path.split("/")[1:]]
                if parts[:2] == ["arcade", "stream"] and len(parts) >= 4:
                    self.current_game = f"{parts[2]}%{parts[3]}"
                elif parts[:2] == ["console", "stream"] and len(parts) >= 3:
                    self.current_game = f"{parts[2]}%"
                self._display(raw, path)
            # ASSUMPTION PX-REPLIES: on 8.0.17 controls answer 200 with an empty body, even for missing
            # artwork; /defaultmarquee answers {"status": "ok"}.
            if path == "/defaultmarquee":
                return 200, "application/json", '{"status": "ok"}'
            if path == "/attract/stop":  # 8.2.0; 8.0.17 answered empty
                return 200, "application/json", '{"status":"stopped","stopped":["widgets"]}'
            return 200, "text/plain", ""
        return 404, "text/plain", "404 page not found"

    def handle_post(self, raw: str, body: bytes) -> tuple[int, str, str]:
        """(status, content type, body) for one POST: only the artwork browser's list."""
        with self._lock:
            self.requests.append(raw)
            self.posts.append((raw, body.decode(errors="replace")))
        if raw.split("?", 1)[0] != "/api/images/list":
            return 404, "text/plain", "404 page not found"
        try:
            name = json.loads(body or b"{}").get("name", "")
        except (json.JSONDecodeError, AttributeError):
            return 400, "text/plain; charset=utf-8", "bad request"
        if not name:
            return 200, "application/json", "null"
        if name not in self.folders:
            return 400, "text/plain; charset=utf-8", f"open {ROOT}/{name}: no such file or directory"
        entries = [
            {"name": f, "system": name, "urlPath": f"/images/{name}/{f}", "imagePath": f"{ROOT}/{name}/{f}"}
            for f in self.folders[name]
        ]
        return 200, "application/json", json.dumps(entries, indent=1)

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self) -> None:  # noqa: N802 (http.server's naming)
                self._answer(None)

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                self._answer(self.rfile.read(length) if length else b"")

            def _answer(self, body: bytes | None) -> None:
                if fake.slow_s:
                    time.sleep(fake.slow_s)
                if self.path.split("?", 1)[0] in fake.hang:
                    # ASSUMPTION PX-BRIGHTNESS: seen on hardware, /ledstrip/getbrightness never answers when
                    # strips are configured but not connected. Hold the request until the client gives up.
                    time.sleep(30)
                    return
                if fake.drop:
                    self.close_connection = True
                    self.connection.shutdown(socket.SHUT_RDWR)
                    return
                status, ctype, text = fake.handle(self.path) if body is None else fake.handle_post(self.path, body)
                data = text.encode()
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, format: str, *args: Any) -> None:
                pass

        return Handler
