"""Every pixelweb behavior this server relies on, and whether hardware has confirmed it.

The same scheme as the sibling servers: each claim has an id that the code cites
where it depends on it (``# ASSUMPTION PX-QUEUE``), that a test cites, that
HARDWARE_VALIDATION.md cites in the step confirming it, that the README's
verification table lists, and that ``mcp-server-pixelcade doctor`` prints while
it's unconfirmed. tests/test_assumptions.py fails if they drift apart.

Sources, read 2026-10: Pixelcade's API reference (pixelcade.org/developers), the
Pulse page (pixelcade.org/pulse), the release notes (pixelcade.org/release-notes,
through pixelweb 8.0.17), and Pixelcade's own Batocera hook scripts
(github.com/alinke/pixelcade-linux, batocera/scripts/). Nothing has been seen on
the owner's marquee until the first hardware run (SEEN, 2026-10-22); later runs have
their own descriptions below. To record a result, set ``status`` to
"hardware-verified" (or "hardware-contradicted"), say what you saw in ``note``.

Confidence is about the *claim*, judged from its source:
  high   - documented, and used the same way by Pixelcade's own scripts
  medium - documented, but not used by anything we can read
  low    - our own guess; the simulator implements it but nothing confirms it
"""

from __future__ import annotations

from .registry import Assumption, Confidence, Status, by_id
from .registry import contradicted as _contradicted
from .registry import unverified as _unverified

# Confidence and Status are re-exported (no_implicit_reexport): callers may need the literal types.
__all__ = ["ASSUMPTIONS", "BY_ID", "Assumption", "Confidence", "Status", "contradicted", "unverified"]

DOCS = "pixelcade.org/developers"
SCRIPTS = "pixelcade-linux batocera/scripts"
RELEASES = "pixelcade.org/release-notes"
SEEN = "Seen 2026-10-22 on a V2 LED (firmware PIXR0023), pixelweb 8.0.17 on Batocera 43, from a Proxmox LXC: "
SEEN_8_2 = (
    "Seen 2026-12-05 on the same V2 LED (firmware PIXR0023), pixelweb 8.2.0, through the `call` command on a "
    "Proxmox LXC plus raw curl from the LAN; the owner watched the marquee: "
)


ASSUMPTIONS: tuple[Assumption, ...] = (
    Assumption(
        "PX-GET-API",
        "Every control is an HTTP GET on port 8080; options are query parameters, some of them bare flags "
        "(?nogif, ?nointerrupt), and spaces in ROM names are sent as %20.",
        f"{DOCS}; {SCRIPTS} (rawurlencode, curl)",
        "high",
        status="hardware-verified",
        note=SEEN + "the marquee for 'Super Mario World 2 - Yoshi's Island (USA)' showed, sent as ...%20Yoshi%27s"
        "%20Island%20%28USA%29; flags like ?nogif and scroll=false work. pixelweb matches artwork by exact name: "
        "the ROM's '(USA) (Rev 1)' found nothing, so the default marquee showed.",
    ),
    Assumption(
        "PX-INFO",
        "/info returns JSON with type, resolution, v2board, firmwareVersion, softwareVersion, hasLEDStripSupport, "
        "ledStrip, ledStripBrightness and ledStripNumPixels.",
        f"{DOCS} (Device Information example)",
        "medium",
        status="hardware-verified",
        note=SEEN + "every field present, plus many more: platform, arcadeFrontend 'Batocera', ledActive, "
        "noAnimatedMarquees (the 8.x 'static PNG marquees only' setting, now in get_status), sidekick, "
        "sidekick-ids, sidekick-models, sidekickOnly, centerMatrixResolution, isMiSTer, vestaboard*.",
    ),
    Assumption(
        "PX-CURRENTGAME",
        "/currentgame returns the last game or system marquee shown, by anyone (the frontend's hooks, the "
        "screensaver, this server), as 'system%rom', or 'system%' after a system marquee; text and animations "
        "don't change it. (The game-selected hook's comment says 'system,rom'.)",
        f"{SCRIPTS} game-selected; {DOCS}; hardware",
        "medium",
        status="hardware-verified",
        note=SEEN + "'neogeo%eightman' ('%', not a comma). It followed every marquee: scrolling gave "
        "genesis%Old-Towers; show_text and play_animation left it; show_console_marquee snes made it 'snes%'; "
        "show_game_marquee galaga made it mame%galaga. The claim used to say it was the frontend's selection; "
        "it isn't, so the server remembers the frontend's itself (server._Marquees); in one session, Galaga "
        "then show_current_game restored the frontend's gba/SpaceTwins. During the random-video "
        "screensaver it changed with each video (mystwaru, eightman, circusc), so "
        "the screensaver's game-selected events update it even while attract mode holds the marquee: after the "
        "screensaver, it names the last video's game, not the user's selection.",
    ),
    Assumption(
        "PX-LISTS",
        "/arcade/list, /still/list and /animations/list return a list of names.",
        DOCS,
        "low",
        status="hardware-contradicted",
        note=SEEN + "all three answer 404 (so do the documented /list/image/<system>, /list/image/all and "
        "/list/video, which may be LCD-only). list_artwork uses PX-IMAGES-LIST instead.",
    ),
    Assumption(
        "PX-IMAGES-LIST",
        'POST /api/images/list with the JSON body {"name": "<folder>"} lists /userdata/system/pixelcade/<folder> '
        "as [{name, system, urlPath, imagePath}], name being a file name; a missing folder answers 400 (plain text "
        "'open <path>: no such file or directory'), and an empty name answers null.",
        "pixelweb's own web page (its artwork browser's script); checked on hardware",
        "high",
        status="hardware-verified",
        note=SEEN + "mame: 12,415 files (10,291 PNG, 2,124 GIF; 2 MB of JSON in 0.07 s); animations: 702 PNG; "
        "console, user and system folders too; 'still' has no folder. The one POST this server sends: a read. "
        "Undocumented, so a pixelweb update could change it.",
    ),
    Assumption(
        "PX-REPLIES",
        'Controls answer 200 with an empty body (/defaultmarquee: {"status": "ok"}; on 8.2.0 /attract/stop: '
        '{"status":"stopped","stopped":["widgets"]}), even when the artwork is missing; an endpoint this '
        "pixelweb doesn't have answers 404 '404 page not found'.",
        "pixelweb is a Go net/http server; hardware",
        "low",
        status="hardware-verified",
        note=SEEN + "every control call answered 200 with nothing in the body; /arcade/stream/mame/nosuchgame "
        "answered 200 too, so a reply can't say whether artwork exists (list_artwork can). The claim used to "
        "say 'a short body'. " + SEEN_8_2 + "/attract/stop now answers the JSON above (the claim was corrected "
        "to say so); overlays for a missing GIF and a PNG-only game still answered 200 and empty.",
    ),
    Assumption(
        "PX-TEXT",
        "/text takes the message in t=, with line breaks as the literal two characters \\n, plus c=, s=, l=, "
        "scroll=, lines=, blink= and left=.",
        DOCS,
        "medium",
        status="hardware-verified",
        note=SEEN + "color, two fixed lines from a literal \\n (sent %5Cn), blink on 'PLAYER 1', and four "
        "left-justified lines all showed as documented. blink's 9-character limit is from the docs, not tried.",
    ),
    Assumption(
        "PX-QUEUE",
        "A call with l=N (N >= 1) joins a queue; a call without l interrupts and clears it. Queued calls from "
        "scripts carry event=FEScroll.",
        DOCS,
        "medium",
        status="hardware-verified",
        note=SEEN + "a marquee queued with l=5&event=FEScroll played for about 5 s, then text queued with l=1 "
        "scrolled once; blank_display (no l) interrupted.",
    ),
    Assumption(
        "PX-HOLD",
        "l=-1, documented as 'infinite until next command', shows text once and then the marquee goes blank; "
        "l=99999 holds it until interrupted, and a plain call followed by the same call with l=99999 shows it "
        "at once (the plain call interrupts and clears the queue) and holds it.",
        f"{DOCS} (Looping & Queue System); hardware",
        "medium",
        status="hardware-verified",
        note=SEEN + "text?t=HELLO&l=-1 showed once, then blank; HOLD ONE with l=99999 replaced Galaga and stayed; "
        "the plain-then-l=99999 pair showed at once and stayed, and a long message sent the same way kept "
        "scrolling for 30 s; scroll=false text stayed. Short text doesn't scroll (it fits). Held text stayed "
        "until scrolling in the frontend replaced it. Not yet seen: the pair while the frontend's own l=99999 "
        "game marquee holds the queue.",
    ),
    Assumption(
        "PX-FRONTEND",
        "EmulationStation's hooks call /console/stream/<system>/?event=FEScroll and "
        "/arcade/stream/<system>/<rom>?event=FEScroll as you scroll (game-selected skips the call when the game "
        "matches /currentgame), and /attract/stop then a queued marquee (l=99999&event=GameStart) on every game "
        "launch, so whatever this server shows lasts until the next frontend event.",
        f"{SCRIPTS} system-selected, game-selected, game-start",
        "high",
        status="hardware-verified",
        note=SEEN + "scrolling in the frontend replaced held text; launching a game (through mcp-server-batocera) "
        "ended a locked clock and showed the game's marquee. Hook scripts from pixelcade-linux (2026-06).",
    ),
    Assumption(
        "PX-WIDGETS",
        "/clock (clockType=, 12h=), /weather (location=), /stocks (tickers=), /sports[/<league>] (teams=) and "
        "/attract show widgets; ?nointerrupt locks one in place (PX-ATTRACT-LOCK); /attract/stop ends them.",
        DOCS,
        "medium",
        status="hardware-verified",
        note=SEEN + "Galaga and Pac-Man clocks (12h=false too), weather (saved location and a ZIP), a stock ticker "
        "and NFL scores all rendered, with no settings beyond the install. ?nointerrupt and /attract: step 5.",
    ),
    Assumption(
        "PX-ATTRACT-LOCK",
        "?nointerrupt locks the marquee: other API calls, this server's included, don't change it until "
        "/attract/stop. Pixelcade's Batocera screensaver-start hook calls /attract?nointerrupt and "
        "screensaver-stop calls /attract/stop, so while the cabinet's screensaver runs, the marquee shows the "
        "attract playlist and ignores both the screensaver's game-selected events and this server.",
        f"{DOCS} (attract mode: 'prevents interruption by other API calls'); {SCRIPTS} screensaver-start, "
        "screensaver-stop",
        "medium",
        status="hardware-verified",
        note=SEEN + "a clock shown with lock=true stayed through frontend scrolling, and show_text over it "
        "answered 200 but didn't show. During the random-video screensaver the marquee stayed in attract mode, "
        "didn't follow the videos and ignored show_text; after stop_widgets it followed the videos. Unknown: "
        "whether queued (l=N) calls wait for the lock, and whether Pulse calls are locked too.",
    ),
    Assumption(
        "PX-OVERLAY",
        "GET /animation/overlay/<console>/<rom> plays <rom>'s GIF once over the marquee and answers 200 with an "
        "empty body. With no GIF (a missing game, or a PNG only) it answers the same and plays nothing. A second "
        "overlay replaces the first at once. It plays through a ?nointerrupt lock and doesn't move /currentgame. "
        "Bare ?return hands the marquee back when the GIF has finished; ?return=<seconds> after that long, even "
        "mid-GIF; without either the marquee is left blank. /animation/overlay/mameoutput/<effect> plays a game "
        "event effect.",
        f"{DOCS} (overlay animations, read 2026-12-03)",
        "medium",
        status="hardware-verified",
        note=SEEN_8_2 + "with the frontend on 1941, mame/1942 played once and 1941 came back by itself after "
        "about 10 s; ?return=5 brought it back sooner; no return left it blank; 1943 about 3 s after 1942 "
        "replaced it at once, and 1941 came back; get_status and /currentgame still said mame/1941. Under a "
        "locked clock the overlay played, and the clock (not 1941) showed afterwards; the clock hadn't been seen "
        "before the overlay that time (seen once, not explained; a second lock showed it at once). mame/nosuchgame "
        "and the PNG-only 'Pac & Pal' answered 200, empty, and nothing changed. mameoutput/generic_shot played "
        "briefly and 1941 came back (a first send at 20:01:51 UTC wasn't watched). The claim was corrected from "
        "the docs: a second overlay overlaps the first; errors for a missing GIF. Not covered, and dropped from "
        "the claim: whether it bypasses the queue, whether loop parameters apply, the 'Write in progress' error, "
        "an LCD. The user folder works as <console> too: on 2027-01-01 (pixelweb 8.2.1), with mame/alien3 running, "
        "user/nicks-arcade-1 played once and the game's marquee came back. During the cabinet's screensaver "
        "user/agent-waiting-1 played once, and then the marquee of the game in the screensaver (Doom) showed.",
    ),
    Assumption(
        "PX-EFFECTS-LIST",
        'GET /effects/list returns {"count": N, "lcdListed": bool, "effects": [{"name", "led", "lcd", "play"}]}, '
        'with an "event" string on some rows only: every mameoutput effect this setup can play, led being true '
        "when the LED has the GIF. Documented as needing pixelweb 8.0.26 or newer.",
        f"{DOCS} (effects list, read 2026-12-03)",
        "medium",
        status="hardware-verified",
        note=SEEN_8_2 + "200, application/json, count 147, lcdListed false, every row led true and lcd false; "
        "18 rows carry event (generic_shot: 'shot fired', 1player, generic_death, ...), the rest don't. The claim "
        "was corrected from the docs, which show event on every row. list_event_effects matched it. The 'play' "
        "path is never used: paths are built in server.py. Not covered: the 404 on a pixelweb older than 8.0.26 "
        "(inferred from PX-REPLIES; the server relies on it for its 'needs 8.0.26' message), an led false row "
        "(none on this setup).",
    ),
    Assumption(
        "PX-DEFAULT-MARQUEE",
        "pixelweb 8.0.14 and later have GET /defaultmarquee, which shows the default marquee "
        "(console/default-marquee.png) on the LED and LCD when called with no parameters; older versions answer 404.",
        f"{RELEASES} (8.0.14); {DOCS} (default marquee path)",
        "low",
        status="hardware-verified",
        note=SEEN + 'GET /defaultmarquee answered 200 {"status": "ok"} and showed the Batocera marquee (this '
        "install's default). Only in the release notes, not the API reference; how it interacts with the queue "
        "and the attract lock isn't known.",
    ),
    Assumption(
        "PX-ZONES",
        "Pulse zones are named (left_strip, right_strip, ...) or numbered 0-35; effects are "
        "/ledstrip/zone/<z>/effect/<name>, fills /ledstrip/zone/<z>/flood, and clearing one zone has two "
        "documented forms: /ledstrip/zone/<z>/clear (id or name; clears and stops effects) and "
        "/ledstrip/<z>/clear (blanks the zone). The server sends the first.",
        f"{DOCS} (Pulse API, read 2026-12-03)",
        "medium",
        note="Earlier readings of the reference showed only the second form, which looked like a typo. Now both "
        "are documented; the server sends zone/ because it matches effect and flood and says it stops effects. "
        "Not seen on hardware (no strips connected yet): if zone/ doesn't clear, try the other form.",
    ),
    Assumption(
        "PX-ZONE-STOP",
        "GET /ledstrip/zone/<z>/stop stops the effect running on one zone (id or name), and "
        "/ledstrip/zone/all/stop stops effects on every zone, without turning the LEDs off (clear does that). "
        "What the LEDs show after a stop (frozen on the last frame, dark, or something else) is not documented "
        "and is unknown.",
        f'{DOCS} (Pulse API, read 2026-12-03: "Stop effects on a specific zone (by ID or name) or on all zones")',
        "medium",
        note="Not seen on hardware (no strips connected yet). The reference only gives the examples "
        "/ledstrip/zone/0/stop and /ledstrip/zone/all/stop and says to use clear to also turn the zone off. "
        "The server sends the literal segment all itself when no zone is given; a zone named all is refused. "
        "HARDWARE_VALIDATION.md step 6 records what the LEDs show afterwards.",
    ),
    Assumption(
        "PX-BATCH",
        "GET /ledstrip/batch/simple?zones=<z>,<z>&effect=<e>[&r=&g=&b=&speed=&loops=&reverse=true&intensity="
        "&duration=] starts one effect on several zones in one request: zones is a comma-separated list of "
        "zone names or ids, effect is a query value (not a path segment), and the parameters are the single-zone "
        "ones without r2/g2/b2 (the secondary color is documented for the single-zone endpoint only). The server "
        "sends it for two or more zones and the single-zone path for one. It encodes the list's commas as %2C, "
        "as it does for the stocks tickers.",
        f'{DOCS} (Pulse API, read 2026-12-03: /ledstrip/batch/simple, zones "Comma-separated list of zone '
        'names or IDs (required)")',
        "medium",
        note="Not seen on hardware (no strips connected yet). The reference shows literal commas in zones=; "
        "%2C is the same character once decoded, but whether pixelweb decodes the query before splitting is "
        "unknown, so HARDWARE_VALIDATION.md step 6 tries both. Defaults and the reply are undocumented. "
        "Whether the strips start in step is the point of the endpoint, and unproven. Duplicate zones are "
        "refused by the server, because what pixelweb does with them is unknown; so are zones that name the "
        "same strip twice by name and by number, which the server can't detect. The fuller /ledstrip/batch "
        "form (zone~effect~r~g~b~speed~loops~reverse joined with @) is not used.",
    ),
    Assumption(
        "PX-BRIGHTNESS",
        "/ledstrip/brightness/<0-255> sets the strips' brightness and /ledstrip/getbrightness reads it back "
        "from the board.",
        f"{DOCS} (Pulse API)",
        "medium",
        note="Documented; needs strips connected to check. Seen 2026-10-22 with strips configured in pixelweb "
        "(ledStrip true, 50 LEDs) but none connected: /ledstrip/getbrightness never answered (30 s), so get_status "
        "and doctor wait only PULSE_STATUS_TIMEOUT_S (2 s) and report pulse.responding false.",
    ),
    Assumption(
        "PX-POWER",
        "Each WS2812B LED draws up to 60 mA at full white. The V2 board can power up to 90 LEDs itself, provided "
        "brightness is reduced; more than that needs an external 5 V supply with a common ground. Its thermal "
        "protection cuts brightness to 50% at 55 C and 25% at 60 C, stops all effects and turns the LEDs off at "
        "65 C, and recovers below 48 C. Hence the default brightness cap of 128, and a warning when /info "
        "reports more than 90 LEDs.",
        "pixelcade.org/pulse (Powering and Safety, read 2026-12-03)",
        "high",
        note="Pixelcade's own guidance. The same page also warns not to power more than 40 LEDs directly from the "
        "board, so 90 is the ceiling at reduced brightness, not a safe default. /info has no temperature field, "
        "so the server can't read the board's temperature or tell when protection has kicked in. The cap is a "
        "safety margin, not a measured limit.",
    ),
)

BY_ID = by_id(ASSUMPTIONS)


def unverified() -> list[Assumption]:
    """Not checked on hardware yet: the code relies on them on the strength of docs or source alone."""
    return _unverified(ASSUMPTIONS)


def contradicted() -> list[Assumption]:
    """Checked on hardware and found wrong: the code no longer relies on them (see each ``note``)."""
    return _contradicted(ASSUMPTIONS)
