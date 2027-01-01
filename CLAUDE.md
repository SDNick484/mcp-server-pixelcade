# CLAUDE.md

## What this is

`mcp-server-pixelcade`: an MCP server that drives a Pixelcade LED marquee (V2 board) and Pixelcade Pulse
lighting through **pixelweb**, Pixelcade's HTTP listener on the arcade host (Batocera, port 8080).
Sibling project to `mcp-server-onkyo` and `mcp-server-shieldtv`, and follows the same conventions.

**This is a learning project.** The owner wants to understand how MCP servers are built, so explain the
reasoning behind non-obvious changes instead of only making them.

## Layout

- `src/pixelcade_mcp/config.py`: settings (`PIXELCADE_URL`, brightness cap), vocabularies (colors, zones,
  clock styles, leagues) and the validators that keep arguments from becoming other URLs
- `src/pixelcade_mcp/client.py`: `PixelcadeClient` (one httpx client), hand-built URLs, response parsers,
  `PixelcadeError`
- `src/pixelcade_mcp/server.py`: MCP tools (`MCPServer` from `mcp` 2.x); every action goes through `_send`,
  which honors dry run and returns an `ActionResult`
- `src/pixelcade_mcp/assumptions.py`: every pixelweb behavior relied on, by id, with source and status
- `src/pixelcade_mcp/doctor.py`: layer-by-layer checks; `STEP` maps layers to HARDWARE_VALIDATION.md steps
- `src/pixelcade_mcp/sim/fake_pixelweb.py`: wire-level fake pixelweb (real HTTP, raw paths recorded,
  `routes`/`slow_s`/`drop` faults); used by the tests and `simulate`
- `src/pixelcade_mcp/logsafe.py`, `tasks.py`, `ratelimit.py`, `feedback.py` (and their tests;
  `feedback.py` is carried unregistered, so no tool uses it): shared with the sibling
  servers, synced from `mcp-server-shared` by `scripts/sync_shared.py` at the commit in `shared.lock`.
  `tasks.py` and `ratelimit.py` aren't used here yet. `remote.py` (and `test_remote.py`): the Streamable
  HTTP transport behind Cloudflare Access, for `serve --http`.
- `src/pixelcade_mcp/effects.py`: Pulse effect catalog (reference data, not an allow-list)
- `src/pixelcade_mcp/cli.py`: `serve` (default; stdio, or `--http` on 127.0.0.1:8718/pixelcade/mcp through
  `remote.py`), `doctor` (`check`), `simulate`, `call`
- `deploy/alpine/`: install on Alpine (venv, `mcp-pixelcade` user, `/etc/.../env`, an OpenRC service
  running `run.sh serve --http`, a `PATH` command that drops to the user; caller's environment beats the
  file); `smoke-test.sh` runs in CI. Keep it in step with mcp-server-batocera's, whose `setup-arcade.sh`
  installs both and enables both services. Access settings go in the env file, never
  `--insecure-no-auth` in the service.
- `deploy/app.toml`, `deploy/release/`: continuous deployment through ha-deploy's release mode (its
  `docs/contract.md` is the format). `build.sh` builds one release unprivileged into `$HADEPLOY_OUT`
  (a `--copies` venv and `run.sh`); `rehearse.sh` (the CI `release` job) runs a real adopt, deploy, and
  rollback. The init script and the command on `PATH` use `/opt/mcp-server-pixelcade/current` when it
  exists. A release is built in one place and run from another, so nothing may start the server through
  `venv/bin/mcp-server-pixelcade`: use `python -m pixelcade_mcp`.
- `examples/home-assistant-agent-marquee/`: a Home Assistant package, automation, GIFs (drawn by `make_gifs.py`,
  which needs Pillow) and saved vigil answers; the server isn't involved. `tests/test_agent_marquee_example.py` checks
  its templates, overlay URL and GIFs (dev deps `jinja2`, `pyyaml`). Placeholders only.
- `tests/`: `conftest.py` (a `FakePixelweb` per test; `MockPixelweb` on `httpx.MockTransport` only for
  failures a socket can't produce, like DNS errors), `test_config`, `test_client`, `test_tools` (in-process
  MCP `Client`, dry run, faults), `test_cli`, `test_assumptions`, `test_logsafe`, `test_stdio`, `test_remote`
  (shared: the transport), `test_http_tools` (these tools over HTTP with signed Access assertions).
  Async tests use anyio's plugin, not pytest-asyncio.

## Rules for changes

- **Paths are built only in `server.py`, from constants plus validated segments.** Never let an argument
  choose an endpoint. `/quit`, `/reboot`, `/shutdown`, `/arcade/write`, `/upload*`, `/settings`,
  `/update/*`, `/ledstrip/numpixels`, OAuth and Vestaboard stay out unless the owner decides otherwise;
  update README and tests together if that changes.
- Every model-supplied path value goes through `config.path_segment` (or a stricter validator) and is
  percent-encoded with `quote(safe="")` by `client.build_path`.
- Pulse brightness and effect intensity respect `Settings.pulse_max_brightness` (default 128): the V2
  board can power up to 90 LEDs itself at reduced brightness (PX-POWER).
- Raise `PixelcadeError` (a `ToolError`) for anything the model or user can act on.
- Log to **stderr only**. stdout is the MCP stdio transport.
- Every tool has a `title`, explicit `ToolAnnotations`, and constrained args via
  `Literal`/`Annotated[..., Field(...)]`. `test_tools.py` enforces this.
- **Actions go through `_send`** (dry run, then the GET, then an `ActionResult`: `pixelcade`, `outcome`,
  `detail`, `sent`, `warnings`). Don't call `client().get` from an action tool directly.
- **Don't invent pixelweb behavior.** Anything not seen on hardware goes in `assumptions.py`, is cited where
  the code relies on it (`# ASSUMPTION PX-...`), is implemented the same way in `fake_pixelweb.py`, gets a
  test, a HARDWARE_VALIDATION.md step and a README table row. `tests/test_assumptions.py` fails if they drift.
- **Shared files are changed in `mcp-server-shared`, never here**: the `shared-drift` CI job fails on an
  edited copy. Then `python scripts/sync_shared.py --update` here, and commit the files with `shared.lock`.

## pixelweb facts the code depends on

The authoritative list, with ids and status, is `assumptions.py`; this is the readable summary.

From pixelcade.org/developers and Pixelcade's Batocera hook scripts (github.com/alinke/pixelcade-linux,
`batocera/scripts/`), and from the hardware runs; each id's status is in `assumptions.py`:
- All control is GET. Flags are bare (`?nogif`, `?nointerrupt`, `?cycle`); the hook scripts encode
  spaces as `%20` (RFC 3986 unreserved characters only), so URLs are built by hand, not with `params=`.
- The one POST is a read: `/api/images/list` with `{"name": "<folder>"}`, the endpoint pixelweb's own web
  page uses (`list_artwork`, PX-IMAGES-LIST, seen on hardware). The documented `/arcade/list`,
  `/still/list` and `/animations/list` are 404 on 8.0.17 (PX-LISTS, contradicted).
- `/currentgame` is the last game or system marquee shown **by anyone** (frontend, screensaver, us):
  `mame%digdug`, or `snes%` after a system marquee. So `show_current_game` can't just read it: the server
  remembers the frontend's own (`server._Marquees`), reading it before each marquee it shows.
- Controls answer 200 with an empty body, even for missing artwork (PX-REPLIES); on 8.2.0 `/attract/stop`
  answers `{"status":"stopped","stopped":["widgets"]}`.
- Text line breaks are the literal two characters `\n` inside `t=`.
- Queueing: `l=N` (N >= 1) queues; a call without `l` interrupts and clears the queue. Scripted queue
  items carry `event=FEScroll`.
- Zone stop (end an effect, LEDs not turned off) is `/ledstrip/zone/{zone}/stop`; no zone sends the server's
  own literal `all`, never a caller's value. What the LEDs show afterwards is unknown (PX-ZONE-STOP).
- One effect on several zones (`also_zones`, at most 6 zones in all) is `/ledstrip/batch/simple?zones=a%2Cb&effect=e&...`:
  the effect is a query value there, `color2` is refused (documented for one zone only), and the single-zone
  path is sent for one zone (PX-BATCH).
- Zone clear is `/ledstrip/zone/{zone}/clear`, like effect and flood (PX-ZONES). The reference also documents
  `/ledstrip/{zone}/clear`; the fake accepts both, the server sends the first.
- EmulationStation hooks call `/arcade/stream/...?event=FEScroll` on scroll and `/attract/stop` on every
  game launch, so anything we show is temporary.
- `?nointerrupt` locks the marquee against *all* other API calls until `/attract/stop`. Pixelcade's
  screensaver-start hook calls `/attract?nointerrupt`, so during the cabinet's screensaver our calls answer
  OK but change nothing; `stop_widgets` releases it (PX-ATTRACT-LOCK).
- `/animation/overlay/{system}/{rom}` (GIF only) plays once over the marquee; `?return` (what `play_overlay`
  sends by default) or `?return=N` hands it back to the current game by itself, so `_Marquees` isn't
  involved. `system=mameoutput` plays a game event effect, and `/effects/list` lists them (pixelweb 8.0.26+;
  `event` on some rows only). Seen on 8.2.0 (PX-OVERLAY, PX-EFFECTS-LIST): no `return` leaves the marquee
  blank, a second overlay replaces the first, overlays play through a lock, `/currentgame` doesn't move, and
  a missing GIF or PNG-only game answers 200 and empty and plays nothing. The `user` folder works as `{system}`
  (seen on 8.2.1).
- `/defaultmarquee` exists from pixelweb 8.0.14 (release notes only, PX-DEFAULT-MARQUEE). Pixelweb 8.x is
  otherwise Sidekick work; the API we use is unchanged.

Unknowns to confirm on the real board: whether `/news` exists.

## Releases

Version lives only in `src/pixelcade_mcp/__init__.py` (`pyproject.toml` reads it). Bump it and add a
CHANGELOG.md section for every release: pip treats a same-version install as already satisfied. Pushing
tag `vX.Y.Z` runs `.github/workflows/release.yml` (PyPI trusted publishing, then a GitHub release).
CONTRIBUTING.md has the steps and the one-time PyPI setup.

## Commands

```sh
pip install -e ".[dev]" && pytest && ruff check . && ruff format --check . && mypy
mcp-server-pixelcade doctor [--json | --verbose] | simulate [--write-config DIR] | call <tool> k=v [--dry-run] | (serve [--dry-run] [--http])
```

Real hardware: `doctor`, then HARDWARE_VALIDATION.md. Record results in `assumptions.py` and the README table.
