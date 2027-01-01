# Hardware validation (Pixelcade LED, V2 board)

Steps 1 to 5 and 7 have run on a real Pixelcade (V2 board, pixelweb 8.0.17, 2026-10-22), and steps 2.8
and 2.9 on the same board with pixelweb 8.2.0 (2026-12-05); step 6 (Pulse) waits for strips.
The server was built from Pixelcade's API
reference and its Batocera hook scripts, and tested against a wire-level fake pixelweb
(`src/pixelcade_mcp/sim/fake_pixelweb.py`, real HTTP). Each step depends only on the ones before it and
names the assumptions it confirms (ids, claims and sources are in `src/pixelcade_mcp/assumptions.py`).

Plan on 30-40 minutes, plus step 6 once the Pulse strips and their power supply are in. `doctor` points
at steps 1, 5 and 6 by number, so keep the numbering if you edit this file.

## What's new and unconfirmed

| Feature | Status | Step |
| --- | --- | --- |
| `doctor` (TCP, /info, frontend game, Pulse) | verified on hardware (Pulse with strips not yet) | 1 |
| Game, system and animation marquees; `show_current_game` | verified on hardware | 2 |
| `show_text` options and queueing | verified on hardware | 3 |
| Widgets (themed clocks, weather, stocks, sports, attract) | verified on hardware | 4 |
| Interplay with the frontend's own marquee changes | verified on hardware | 5 |
| The screensaver's attract lock; `stop_widgets` releasing it | verified on hardware | 5 |
| `show_default_marquee` (pixelweb 8.0.14+) | verified on hardware | 2 |
| `play_overlay` (GIF overlays, `return_after`) | verified on hardware (queue and loops not tried) | 2.8 |
| `list_event_effects`, game event effect overlays | verified on hardware (the 404 on pixelweb < 8.0.26 not seen) | 2.9 |
| Pulse effects, fills, clearing, brightness cap | verified against simulator only | 6 |
| Dry run and ActionResult | verified on hardware | 7 |
| Log redaction (shared logsafe.py) | verified on hardware | 1 |

## Before you start

- The arcade on, Batocera at the frontend, and its IP address.
- A machine on the same LAN with this repo:

```sh
git clone https://github.com/SDNick484/mcp-server-pixelcade.git && cd mcp-server-pixelcade
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -q                          # expect: all passed
export PIXELCADE_URL=192.0.2.20
mkdir -p captures
```

**Or on an Alpine machine on the LAN** (e.g. a Proxmox LXC), installed with `deploy/alpine/` or
mcp-server-batocera's `setup-arcade.sh`: skip the clone, venv and `export`, set PIXELCADE_URL in
`/etc/mcp-server-pixelcade/env`, and run the `mcp-server-pixelcade ...` commands below as they are, as root over SSH.
Replace `curl` with `wget -qO-` there, or `apk add curl`.

**Tool calls** use `mcp-server-pixelcade call <tool> key=value ...`, through the same MCP layer the model
uses; `call tools` lists them. Every action's result includes `sent`, the exact GET that went to pixelweb,
which is what to compare when something looks wrong. Watch the marquee while you go.

To rehearse first: `mcp-server-pixelcade simulate --write-config /tmp/pxsim`, then in another terminal
`unset PIXELCADE_URL; export PIXELCADE_CONFIG_DIR=/tmp/pxsim`. The simulator prints every request it gets.

## 1. Connection and doctor

Confirms PX-INFO.

1. `mcp-server-pixelcade doctor`. Expect `ok` for config, tcp and info, with `LED 128x32, V2 board True`.
2. `curl -s http://$PIXELCADE_URL:8080/info > captures/info.json`. **Record** which of the fields in
   PX-INFO are present, and the pixelweb version. If doctor says it's older than 8.0.14, update
   Pixelcade before step 2.7, or skip that step.
3. `doctor --json > captures/doctor.json`: the address should read `x.x.x.20` (redaction).

## 2. Marquees

Confirms PX-GET-API, PX-CURRENTGAME, PX-REPLIES, PX-IMAGES-LIST, PX-DEFAULT-MARQUEE, PX-OVERLAY,
PX-EFFECTS-LIST; PX-LISTS was contradicted here (see 5).

1. `call show_game_marquee system=mame rom=galaga`: the Galaga marquee appears. **Record** the
   `(pixelweb: ...)` reply in `detail` (PX-REPLIES).
2. A ROM whose name has spaces and parentheses, from your SNES set:
   `call show_game_marquee system=snes rom="Super Mario World (USA)"`. The `sent` path encodes `(` as
   `%28`; **record** whether the right marquee appears (PX-GET-API).
3. `call show_game_marquee system=mame rom=nosuchgame fallback_text="NO ART"`: **record** what shows
   and the HTTP status (`curl -si ".../arcade/stream/mame/nosuchgame" | head -1`).
4. `call show_console_marquee system=snes`, then `call play_animation name=0rain` (or a name from step 5).
5. Artwork lists. The documented `/arcade/list`, `/still/list` and `/animations/list` answer 404 on
   pixelweb 8.0.17 (PX-LISTS, contradicted); pixelweb's own web page lists a folder with
   `POST /api/images/list` (PX-IMAGES-LIST):
   `curl -s -X POST -H Content-Type:application/json -d '{"name":"mame"}' http://$PIXELCADE_URL:8080/api/images/list | head -c 300`.
   Then `call list_artwork folder=mame contains=pac`, `folder=animations limit=5`, and `folder=still`
   (expect a refusal naming the folder, without the arcade's file path).
6. Scroll to a game in the frontend, then `curl -s http://$PIXELCADE_URL:8080/currentgame`. **Record** the
   exact format (PX-CURRENTGAME). `call show_text text=HI`, then `call show_current_game`: the frontend's
   marquee comes back. If you have a game whose ROM name has a comma (`..., The (USA)`), select it and
   check that `get_status` shows the whole name.
7. `call show_default_marquee`: **record** what appears (the default marquee, on the LED and on an LCD
   if you have one) and `curl -si http://$PIXELCADE_URL:8080/defaultmarquee | head -1` (PX-DEFAULT-MARQUEE).
   On a pixelweb older than 8.0.14, expect a refusal that names 8.0.14.
8. Overlays (PX-OVERLAY). Pick a game with a GIF (`call list_artwork folder=mame kind=animated limit=5`),
   scroll the frontend to a different game, and run `call play_overlay system=mame rom=<gif name>`.
   **Record** whether the GIF plays once and the frontend's game marquee comes back by itself (`sent` should
   end `?return`), the `(pixelweb: ...)` reply, and the response body from
   `curl -si "http://$PIXELCADE_URL:8080/animation/overlay/mame/<gif name>?return" | head -20`. Then
   `return_after=5` (back after about 5 s), `return_after=stay` (**record** what is left on the marquee), and
   two overlays a second apart (**record** whether the second overlaps the first). Run `call get_status`
   afterward and **record** whether `current_game` changed. With a locked clock
   (`call show_widget widget=clock lock=true`), **record** whether an overlay plays; then `call stop_widgets`.
   For the errors, `curl -si "http://$PIXELCADE_URL:8080/animation/overlay/mame/nosuchgame" | head -5`:
   **record** the status and body (PX-REPLIES says missing artwork answers 200 and empty, the docs say it
   is an error), and the status of a PNG-only game's overlay. If you can catch a "Write in progress", record
   that too.

   *2026-12-05, pixelweb 8.2.0 (details in PX-OVERLAY's note):* played once and came back by itself
   (~10 s); `return_after=5` came back sooner; `stay` left the marquee blank; a second overlay replaced the
   first at once; `current_game` didn't move; under a locked clock the overlay played and the clock showed
   afterwards. A missing GIF and a PNG-only game both answered `200` with an empty body and nothing played.
   Not tried: "Write in progress". A ROM name that is a number (`1942`) needed `rom='"1942"'` with the
   `call` of that day; `call` now keeps it as text.

   *2027-01-01, pixelweb 8.2.1:* your own GIFs work too. With a game running, `system=user
   rom=nicks-arcade-1` played once and the game's marquee came back. During the cabinet's screensaver,
   `system=user rom=agent-waiting-1` played once, and then the marquee of the game in the screensaver showed.
9. Game event effects (PX-EFFECTS-LIST). `curl -si "http://$PIXELCADE_URL:8080/effects/list" | head -c 600`:
   **record** the status, the shape, and the pixelweb version (needs 8.0.26; older should be 404, and
   `call list_event_effects` then says so). Then `call list_event_effects limit=5`, and
   `call play_overlay system=mameoutput rom=generic_shot`: **record** whether it plays on the LED and
   whether the marquee returns. Try an effect with `led: false` and **record** the reply.

   *2026-12-05, pixelweb 8.2.0 (details in PX-EFFECTS-LIST's note):* `200`, 147 effects, `lcdListed` false,
   `event` on 18 rows only; `generic_shot` played briefly and the marquee came back. Not run: `led: false`
   (every effect here is `led: true`) and the 404 on an older pixelweb.

## 3. Text

Confirms PX-TEXT, PX-QUEUE, PX-HOLD.

1. `call show_text text="GAME NIGHT 7PM" color=cyan`.
2. Two lines: `call show_text text=$'HIGH SCORE\n999,990' lines=2 scroll=fixed color=yellow`. Expect two
   lines, not a literal `\n` (PX-TEXT).
3. `call show_text text="PLAYER 1" blink_ms=500`, and `left_justify=true` with `lines=4`.
4. Queue: `call show_game_marquee system=mame rom=pacman loops=5`, then right away
   `call show_text text=NEXT loops=1`: Pac-Man for ~5 s, then the text. Then `call blank_display`, which
   interrupts (PX-QUEUE).
5. `call show_text text=HELLO loops=-1`: sends the text, then the same with `l=99999`; expect it to
   stay up (not one pass then blank, which is what `l=-1` does) until the next call (PX-HOLD). Repeat
   with a game running: it should replace the frontend's marquee and stay.

## 4. Widgets

Confirms PX-WIDGETS.

1. `call show_widget widget=clock clock_style=galaga`, then `clock_style=pacman twelve_hour=false`.
2. `call show_widget widget=weather location=94520`, `widget=stocks tickers=AAPL,BTC-USD`,
   `widget=sports league=nfl teams=SF`. **Record** any that don't render (they may need settings in the
   Pixelcade companion app).
3. `call stop_widgets`.

## 5. The frontend

Confirms PX-FRONTEND.

1. `call show_text text="HELLO" loops=-1`, then scroll in the frontend: the game's marquee replaces the text.
2. `call show_widget widget=clock lock=true`, scroll again: the clock stays. Launch a game: the clock stops
   (the game-start hook calls `/attract/stop`). Quit the game.
3. `mcp-server-pixelcade doctor`: the `frontend` line names the last game you selected.
4. `call show_widget widget=clock lock=true`, then `call show_text text=HI`: the text call succeeds but the
   clock stays (PX-ATTRACT-LOCK). **Record** the `(pixelweb: ...)` reply. `call stop_widgets`, then
   `call show_text text=HI`: the text appears.
5. Set the screensaver to *random video* with a 1-minute delay, and wait: Pixelcade's attract mode starts.
   As the screensaver changes videos, the marquee should **not** follow, because attract mode is locked.
   `call show_text text=HI`: **record** whether the marquee changes (expected: no). `call stop_widgets`:
   attract mode ends while the screensaver keeps running; **record** whether the marquee then follows the
   screensaver's videos. Wake the cabinet, then `call get_status`: **record** whether `current_game` is
   the game you had selected or the last screensaver video's (PX-CURRENTGAME).

## 6. Pulse (once the strips are installed)

Confirms PX-ZONES, PX-ZONE-STOP, PX-BATCH, PX-BRIGHTNESS, PX-POWER. Do this only with the strips on their own 5 V supply and a
common ground to the V2 board, unless the total is well under 90 LEDs and brightness is reduced (PX-POWER).

1. `doctor`: the `pulse` line shows the LED count and brightness. **Record** whether it warns about the LED
   count: it should only above 90 (PX-POWER).
2. `call pulse_fill zone=left_strip color=red`, then `call pulse_clear zone=left_strip`. **Record** whether
   the zone clears: the server sends `/ledstrip/zone/left_strip/clear`. If it doesn't, try the other
   documented form, `curl -s "http://$PIXELCADE_URL:8080/ledstrip/left_strip/clear"`, and record which
   one worked (PX-ZONES).
3. `call pulse_effect zone=left_strip effect=rainbow speed=100`, then `effect=mame_pacman`.
   Then `call pulse_stop zone=left_strip` (it sends `/ledstrip/zone/left_strip/stop`) while an effect runs.
   **Record** what the LEDs show afterwards: frozen on the last frame, dark, or something else. Then
   `call pulse_effect` on two zones and `call pulse_stop` with no zone (`/ledstrip/zone/all/stop`): **record**
   whether both stop, and whether the LEDs stay lit (PX-ZONE-STOP). `call pulse_clear` after: they go dark.
4. `call set_pulse_brightness level=64`, then `curl -s .../ledstrip/getbrightness`: 64 (PX-BRIGHTNESS).
   `level=200` is refused with the cap message.
5. With the external supply in place, raise the cap: `PIXELCADE_PULSE_MAX_BRIGHTNESS=255` (or in
   config.json), and check the board's temperature behavior over a few minutes of full white. Pixelcade
   documents brightness dropping to 50% at 55 C and 25% at 60 C, and all effects stopping at 65 C; `/info`
   has no temperature field, so **record** what you see on the strips (PX-POWER).
6. One effect on several zones. `call pulse_effect zone=left_strip also_zones=right_strip effect=rainbow
   speed=100` sends `/ledstrip/batch/simple?zones=left_strip%2Cright_strip&effect=rainbow&speed=100`.
   **Record** whether both strips start, and whether they are in step (the point of the endpoint; run the
   two-call version beside it to compare). The reference shows literal commas, so also try
   `curl -s "http://$PIXELCADE_URL:8080/ledstrip/batch/simple?zones=left_strip,right_strip&effect=rainbow"`
   and **record** whether the %2C form behaved the same, and what pixelweb answers (status and body are
   undocumented). Then `call pulse_effect zone=left_strip also_zones=right_strip effect=chase color=cyan
   speed=60 loops=3 reverse=true intensity=100`: **record** whether every parameter took effect on both
   strips. `intensity=200` is refused with the cap message, `color2=red` is refused with more than one zone,
   and a repeated zone is refused (PX-BATCH). Pass `zone=left_strip also_zones=7` if the board has a strip
   at id 7 and **record** whether pixelweb accepts a name and an id in one list.

## 7. Dry run

1. `export PIXELCADE_DRY_RUN=1`; `call show_text text=X`: `"outcome": "dry_run"` with the GET it would
   send, and the marquee doesn't change. `call get_status` shows `"dry_run": true`.
2. `unset PIXELCADE_DRY_RUN`.

## 8. Recording results

For each assumption a step confirmed, set `status="hardware-verified"` in `src/pixelcade_mcp/assumptions.py`
with what you saw in `note`, and update its row in the README's verification table (`pytest
tests/test_assumptions.py` checks they match). For anything that came out differently, use
`"hardware-contradicted"`, fix the code and the simulator, and add a test.
