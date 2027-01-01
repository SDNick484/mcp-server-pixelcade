# Changelog

## [Unreleased]

### Added

- `examples/home-assistant-agent-marquee/`: a Home Assistant package and automation that play a GIF over the marquee when a Claude Code session waits for a person, read from a [vigil](https://github.com/SDNick484/vigil) hub. It uses pixelweb's overlay URL directly and needs no change to the server.
- `examples/home-assistant-agent-marquee/gifs/`: the three GIFs that example plays (`agent-waiting-1`, `-2`, and `-3`, 128x32, 10 s), original pixel art drawn by `make_gifs.py` in the same folder.
- `pixelcade_play_overlay` plays a GIF once over the marquee through pixelweb's `/animation/overlay/<system>/<rom>` and, by default, sends `?return` so the marquee goes back to the current game by itself (`return_after` takes 1 to 60 seconds, or `"stay"`). With `system=mameoutput` it plays a game event effect. `pixelcade_list_event_effects` (read-only) lists the effects from `/effects/list`, LED-capable ones by default; it needs pixelweb 8.0.26 or newer and says so on a 404. New assumptions PX-OVERLAY and PX-EFFECTS-LIST, seen on hardware since (HARDWARE_VALIDATION.md steps 2.8 and 2.9; see the 2026-12-05 run below).
- `pixelcade_pulse_stop` ends the running effect in one Pulse zone (`/ledstrip/zone/<zone>/stop`), or in all zones (`/ledstrip/zone/all/stop`) when no zone is given, without turning the LEDs off (`pixelcade_pulse_clear` does that). What the LEDs show after a stop is not documented, so it is recorded as unknown (PX-ZONE-STOP, not yet seen on hardware). Same `power-off` tier and Pulse rate limit as `pixelcade_pulse_clear`.
- `pixelcade_pulse_effect` takes `also_zones` (up to 5 more, 6 zones in all): with two or more zones it sends one `/ledstrip/batch/simple?zones=...&effect=...` request so the strips start together, instead of one call per zone. One zone still sends `/ledstrip/zone/<zone>/effect/<effect>` unchanged. Every zone and the effect name get the same validation as before, a repeated zone is refused, `intensity` respects the brightness cap, and `color2` is refused with more than one zone (the batch endpoint documents no secondary color). New assumption PX-BATCH, not yet seen on hardware (HARDWARE_VALIDATION.md step 6.6).
- Continuous deployment with [ha-deploy](https://github.com/SDNick484/ha-deploy)'s release mode: `deploy/app.toml` (the manifest), `deploy/release/build.sh` (an unprivileged build of one release), and a CI `release` job (`deploy/release/rehearse.sh`) that runs a real adopt, deploy, and rollback in an Alpine container. `python -m pixelcade_mcp` now runs the command line.
- CI `audit` job: pip-audit scans the runtime dependencies for known vulnerabilities on every push, PR, and weekly run.
- `deploy/docker/Dockerfile` now runs `serve --http` as its default command (so `--version`, `doctor` and `call` work as one-off commands) and keeps `config.json` in a `/data` volume; added `.dockerignore`, `deploy/docker/smoke-test.sh`, and a CI `docker` job that builds the image and checks it serves.
- `pixelcade_list_artwork` adds a `note` when `contains` or `kind` matches nothing: what was searched, the closest names, and a next step.
- `GET /pixelcade/mcp/healthz`, the health check under the MCP path (the only one a tunnel routing `pixelcade/*` reaches), and both health routes report the installed `commit` and `repo` from `/opt/mcp-server-pixelcade/COMMIT`, which `deploy/alpine/install.sh` now writes (pinning the default source to `main`'s current commit first). `remote.py` and the new `deploy/alpine/commit.sh` synced from mcp-server-shared a48209b; the install needs `git` (it already installed it).
- Every tool now has an authorization tier (`read`, `power-off`, `everyday` or `costly`). None is costly here; no tool asks for confirmation. Costly tools, where a server has them, ask the person for a yes and refuse where the app can't show the prompt.
- `MCP_ALLOWED_SERVICE_TOKENS` and `MCP_AUTOMATION_TIERS` settings (see the README).

### Changed

- The minimum `mcp` is now 2.4 (was 2.3), the release the tests run on, so an upgrade of an existing install moves to it. The minimum PyJWT is now 2.15 (was 2.10): older versions can raise a `RecursionError` in the key lookup of the Cloudflare Access check (GHSA-42vr-xj54-vc7v).
- `pixelcade_pulse_clear` for one zone now sends the documented `/ledstrip/zone/<zone>/clear` (which also stops effects), not `/ledstrip/<zone>/clear`. The simulator accepts both documented forms. All zones is still `/ledstrip/clear`.
- PX-POWER now follows pixelcade.org/pulse: the V2 board powers up to 90 LEDs at reduced brightness, with thermal protection at 55, 60, and 65 C. `get_status` (`pulse.warning`) and `doctor` warn when pixelweb reports more than 90 LEDs. The brightness cap stays 128.
- The Alpine service and the command on `PATH` start the server with `python -m pixelcade_mcp` from the venv beside `run.sh`, and use `/opt/mcp-server-pixelcade/current` when it exists (release mode). A plain `install.sh` install behaves as before.
- A Cloudflare Access service token now gets 403 unless its client ID is in `MCP_ALLOWED_SERVICE_TOKENS`. An admitted token (an automated caller) may only call the tiers in `MCP_AUTOMATION_TIERS` (default `read,power-off`).
- `remote.py` and its tests synced from mcp-server-shared f4719e3 (also `ratelimit.py` and its tests).
- Hardware run 2026-12-05 (pixelweb 8.2.0, HARDWARE_VALIDATION.md steps 2.8 and 2.9): PX-OVERLAY and
  PX-EFFECTS-LIST are verified, both after correcting the claim. A second overlay replaces the first (the
  docs said it overlaps); an overlay with no GIF answers 200 and plays nothing (the docs said it is an
  error), so `play_overlay`'s notes and the simulator now say so; `/effects/list` has `event` on some rows
  only. PX-REPLIES now records that `/attract/stop` answers with a JSON body on 8.2.0. Not yet tried: the
  overlay against the queue and loop parameters, "Write in progress", and `/effects/list` on a pixelweb
  older than 8.0.26.

- PX-OVERLAY now records that overlays also play from the cabinet's `user` folder and during its screensaver (seen
  2027-01-01 on pixelweb 8.2.1), so `pixelcade_play_overlay` with `system=user` plays your own GIFs.

### Fixed

- `mcp-server-pixelcade call` sent a number for a value that looks like one, so `rom=1942` was refused;
  it now keeps text where the tool takes text.
- The README's tool table lists `pixelcade_clear_queue`, and a test now checks the table and the documented `call` commands
  against the server's tools.

## [0.1.0]

First release on PyPI.

### Added

- MCP server for Pixelcade LED marquees (V2 board) and Pixelcade Pulse lighting through pixelweb: game and console marquees, text, animations, widgets, artwork listing, and Pulse effects, fills and brightness (capped by the server).
- CLI: `serve` (stdio, or `--http` behind Cloudflare Access), `doctor`, `call` and `simulate` (a wire-level fake pixelweb, no hardware needed).
- `deploy/alpine/`: OpenRC service and install script.
