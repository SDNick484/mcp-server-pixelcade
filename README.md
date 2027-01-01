# mcp-server-pixelcade

An [MCP](https://modelcontextprotocol.io) server for **[Pixelcade](https://pixelcade.org) LED marquees**
and **Pixelcade Pulse** lighting (WS2812B strips, speaker rings and matrices on a V2 board). It lets an
MCP client such as Claude show game and system marquees, scroll text, run arcade-themed clocks and other
widgets, and drive Pulse lighting effects.

> **Status: early, tested on hardware except Pulse.** On a real V2 board (pixelweb 8.0.17, Batocera 43)
> every marquee, text, widget and frontend tool has been checked, plus dry run; overlays and game event
> effects were checked on pixelweb 8.2.0 (2026-12-05); Pulse waits for strips. See
> [HARDWARE_VALIDATION.md](https://github.com/SDNick484/mcp-server-pixelcade/blob/main/HARDWARE_VALIDATION.md) and the [verification table](#verification-status).

This is not an official Pixelcade project.

## How it works

The Pixelcade installer runs **pixelweb**, a small HTTP listener, on the arcade host (on Batocera:
`/userdata/system/pixelcade/pixelweb`, port 8080, started from `/userdata/system/custom.sh`). Pixelweb
drives the marquee over USB and exposes a [REST API](https://pixelcade.org/developers). This server is a
typed, allow-listed client for that API, so it can run anywhere that can reach the arcade on TCP 8080:
your desktop, a laptop, or a homelab VM. Clients reach it over stdio, or over Streamable HTTP as a
service behind Cloudflare Access ([Service and Cloudflare](#service-and-cloudflare)).

```
MCP client ──stdio──▶ mcp-server-pixelcade ──HTTP :8080──▶ pixelweb (Batocera) ──USB──▶ V2 board ─▶ LED panels
                                                                                              └──▶ Pulse strips
```

## Install

```sh
python -m venv ~/.venvs/pixelcade && . ~/.venvs/pixelcade/bin/activate
pip install mcp-server-pixelcade
```

From source instead (for the newest code, or to run the tests):

```sh
git clone https://github.com/SDNick484/mcp-server-pixelcade.git && cd mcp-server-pixelcade
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]" && pytest
```

Requires Python 3.11+. Then check that pixelweb answers:

```sh
PIXELCADE_URL=192.0.2.20 mcp-server-pixelcade doctor
```

`doctor` checks each layer (TCP, `/info`, the frontend's current game, Pulse) and, when one fails, says
what to try and which [HARDWARE_VALIDATION.md](https://github.com/SDNick484/mcp-server-pixelcade/blob/main/HARDWARE_VALIDATION.md) step covers it. It changes nothing
on the marquee. It ends with the [assumptions](#verification-status) that hardware contradicted (listed; the code
no longer relies on them) and a count of those not yet confirmed; `doctor --verbose` lists those too, and
`doctor --json` always includes both lists.

### Trying it without the arcade

```sh
mcp-server-pixelcade simulate --write-config /tmp/pxsim     # a fake pixelweb; prints every request it gets
export PIXELCADE_CONFIG_DIR=/tmp/pxsim                      # in another terminal
mcp-server-pixelcade doctor
mcp-server-pixelcade call show_text text="GAME NIGHT" color=cyan   # one tool call, as the model makes it
mcp-server-pixelcade call --dry-run blank_display                  # reports the GET it would send
```

### On Alpine (e.g. a Proxmox LXC)

`deploy/alpine/` installs it on an always-on Alpine machine on the same LAN as the arcade, in the
sibling servers' `deploy/alpine/` layout so they can share an LXC: a venv in `/opt/mcp-server-pixelcade`,
a `mcp-pixelcade` system user, every setting in `/etc/mcp-server-pixelcade/env`, an OpenRC service
(`/etc/init.d/mcp-server-pixelcade`), and `mcp-server-pixelcade` on `PATH`, which runs as that user with
those settings, for `doctor` and `call` from a shell.

```sh
git clone https://github.com/SDNick484/mcp-server-pixelcade.git && cd mcp-server-pixelcade
sh deploy/alpine/install.sh                                # as root; re-run to upgrade
vim /etc/mcp-server-pixelcade/env                          # PIXELCADE_URL=<the arcade's IP>
mcp-server-pixelcade doctor
mcp-server-pixelcade call show_text text="GAME NIGHT" color=cyan
rc-update add mcp-server-pixelcade default && rc-service mcp-server-pixelcade start
```

A variable set in your shell beats the env file, so one-off overrides work as usual
(`PIXELCADE_DRY_RUN=1 mcp-server-pixelcade call ...`). mcp-server-batocera's
`deploy/alpine/setup-arcade.sh` installs both arcade servers in a Proxmox container in one go, and
enables and restarts both services. CI runs `deploy/alpine/smoke-test.sh` in a stock
`python:3.12-alpine` container: install, upgrade, the test suite on musl, `doctor` and `call` through the
command on `PATH` against the simulator, and the OpenRC service (as its user, an MCP call over HTTP,
Access settings from the env file).

#### Deployed on every merge (optional)

`deploy/app.toml` is the manifest for [ha-deploy](https://github.com/SDNick484/ha-deploy)'s release
mode, which deploys every merge to `main` whose checks passed and puts the previous release back if
the new one does not come up reporting its commit on `/healthz`. It builds each commit as an
unprivileged user with `deploy/release/build.sh` (a venv and `run.sh`, nothing else), installs it as
`/opt/mcp-server-pixelcade/releases/<sha>`, and points `/opt/mcp-server-pixelcade/current` at it. The
OpenRC script and the command on `PATH` use `current` when it exists and the plain install otherwise,
so one host can move from `install.sh` to release mode without a reinstall: the settings in
`/etc/mcp-server-pixelcade/env` are never touched. On the deploy host, once:

```sh
# as root, after `sh deploy/alpine/install.sh` has been run at some point (user, settings, service)
vim /etc/ha-deploy/projects.conf      # this server's line: mode=release repo=... user=mcp-pixelcade health=...
rc-service ha-deploy reload
su -s /bin/sh deploy -c 'git -C /srv/mcp/mcp-server-pixelcade pull --ff-only'
su -s /bin/sh deploy -c 'ha-deploy adopt mcp-pixelcade --sha "$(git -C /srv/mcp/mcp-server-pixelcade rev-parse HEAD)"'
install -m 0755 /srv/mcp/mcp-server-pixelcade/deploy/alpine/mcp-server-pixelcade /usr/local/bin/   # the command on PATH
rc-update add mcp-server-pixelcade default
```

The CI `release` job (`deploy/release/rehearse.sh`) runs that adoption with the real deployer in an
`alpine:3.24` container, then a deploy of a second commit, and a deploy of a commit that cannot start,
which must end with the previous release running again.

### In a container (optional)

`deploy/docker/Dockerfile` builds a non-root image (user 10001) with an optional `config.json` in the `/data` volume:

```sh
docker build -f deploy/docker/Dockerfile -t mcp-server-pixelcade .
docker run --rm -e PIXELCADE_URL=http://<arcade ip>:8080 mcp-server-pixelcade doctor
docker run -d --name pixelcade -p 127.0.0.1:8718:8718 -v pixelcade-data:/data \
  -e MCP_HTTP_BIND=0.0.0.0 -e PIXELCADE_URL=http://<arcade ip>:8080 \
  -e CF_ACCESS_TEAM_DOMAIN=<team>.cloudflareaccess.com -e CF_ACCESS_AUD=<aud tag> \
  mcp-server-pixelcade
```

Inside the container the server has to listen on `0.0.0.0`, which it refuses without the Access settings.
The container needs TCP 8080 to the arcade (pixelweb); nothing is discovered, so `--network host` is not
required. CI builds the image and checks that it runs as non-root and that `serve --http` answers `/healthz`
(`deploy/docker/smoke-test.sh`). `deploy/docker/docker-compose.yml` is the same image under Compose.

### Service and Cloudflare

The service runs `/opt/mcp-server-pixelcade/run.sh serve --http` under `supervise-daemon` (restarted if
it exits) as `mcp-pixelcade`, logging to `/var/log/mcp-server-pixelcade/server.log`. The HTTP transport
is `remote.py`, shared byte for byte with the sibling servers through
[mcp-server-shared](https://github.com/SDNick484/mcp-server-shared). Its settings are the `MCP_HTTP_*`,
`MCP_PUBLIC_HOSTS` and `CF_ACCESS_*` lines in `/etc/mcp-server-pixelcade/env`:

| Flag | Variable | Default |
| --- | --- | --- |
| `--bind` | `MCP_HTTP_BIND` | `127.0.0.1` |
| `--port` | `MCP_HTTP_PORT` | `8718` (the siblings use 8711 to 8716, Batocera 8717) |
| `--path` | `MCP_HTTP_PATH` | `/pixelcade/mcp` |
| `--public-host` | `MCP_PUBLIC_HOSTS` | none: only loopback Host headers pass |
| | `CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUD` | none: serves only this machine |
| | `MCP_ALLOWED_EMAILS` | anyone Access lets in |
| | `MCP_ALLOWED_SERVICE_TOKENS` | none: a service token is refused (403) unless its client ID is listed |
| | `MCP_AUTOMATION_TIERS` | `read,power-off`: what a listed service token may call (may add `everyday`, never `costly`) |

With Access configured, every request needs a valid Access assertion, checked here: signature (Access's
published keys), the application's audience tag, issuer, expiry, and the email allow-list if set; anything
else gets a plain 403. A Cloudflare Access service token (a job, not a person) is refused unless its client ID
is in `MCP_ALLOWED_SERVICE_TOKENS`; once admitted it may only call the tiers in `MCP_AUTOMATION_TIERS`
([What each caller may do](#what-each-caller-may-do)). Without Access it serves only the machine it runs on: it won't listen on anything
but loopback, won't start with a `--public-host`, and answers 403 to anything a tunnel or proxy forwarded
(`--insecure-no-auth` turns that off for a short trusted-LAN test; don't run the service with it).

To use it as a connector, with cloudflared running on the same machine (keep the `127.0.0.1` bind):

1. **Tunnel route:** a public hostname, say `mcp.example.com`, path `pixelcade/*`, to
   `http://localhost:8718`. Several servers can share the hostname, one path each.
2. **Access application** (self-hosted) covering that hostname and path, with a policy for who may use it
   and Managed OAuth turned on, so Claude's connector can sign in through Access. Note its AUD tag.
3. **The env file:** `MCP_PUBLIC_HOSTS=mcp.example.com`, `CF_ACCESS_TEAM_DOMAIN=<team>.cloudflareaccess.com`,
   `CF_ACCESS_AUD=<the AUD tag>`, then `rc-service mcp-server-pixelcade restart`.
4. **The connector:** `https://mcp.example.com/pixelcade/mcp`.

`GET /healthz` and `GET /pixelcade/mcp/healthz` (the one a tunnel that routes only `pixelcade/*` reaches) answer
without auth, for monitoring, with the commit the install script stamped (`"commit"`, `"repo"`; from
`/opt/mcp-server-pixelcade/COMMIT`). Details are in `src/pixelcade_mcp/remote.py`.

## Use it with an MCP client

```json
{
  "mcpServers": {
    "pixelcade": {
      "command": "/path/to/mcp-server-pixelcade/.venv/bin/mcp-server-pixelcade",
      "env": { "PIXELCADE_URL": "192.0.2.50" }
    }
  }
}
```

For Claude Code: `claude mcp add pixelcade -e PIXELCADE_URL=192.0.2.50 -- /path/to/.venv/bin/mcp-server-pixelcade`.

Running as a service behind Cloudflare Access instead, add `https://<your host>/pixelcade/mcp` as a
connector ([Service and Cloudflare](#service-and-cloudflare)).

## Configuration

| Setting                          | Default                               | What it does                                                   |
| -------------------------------- | ------------------------------------- | -------------------------------------------------------------- |
| `PIXELCADE_URL`                  | `http://batocera.local:8080`          | Where pixelweb listens. A bare host or IP gets `http://` and `:8080` |
| `PIXELCADE_PULSE_MAX_BRIGHTNESS` | `128`                                 | Highest Pulse brightness/intensity the model may set (0-255)   |
| `PIXELCADE_TIMEOUT`              | `10`                                  | Seconds to wait for pixelweb (1-60)                            |
| `PIXELCADE_CONFIG_DIR`           | `$XDG_CONFIG_HOME/mcp-server-pixelcade` | Where an optional `config.json` lives                        |
| `PIXELCADE_NAME`                 | pixelweb's URL                        | How results name the marquee                                   |
| `PIXELCADE_DRY_RUN`              | off                                   | Read pixelweb, change nothing (`serve --dry-run`)              |
| `PIXELCADE_LOG_UNREDACTED`       | off                                   | Show LAN addresses in logs (`--no-redact`); secrets stay hidden |
| `PIXELCADE_DEBUG`                | off                                   | Debug logging (`--debug`)                                      |

`config.json` can hold the same settings as `url`, `pulse_max_brightness`, `timeout_s`, `name` and `dry_run`; environment
variables win. `.local` names need mDNS, which usually doesn't cross VLANs or work in WSL2 without
mirrored networking. A DHCP reservation plus the IP address is the dependable choice.

## Tools

All tools use the `pixelcade_` prefix to eliminate namespace collisions with sibling MCP servers in multi-server agent environments. The CLI supports shorthand names (`call show_text` resolves to `pixelcade_show_text`).

| Tool                             | What it does                                                                                   |
| -------------------------------- | ---------------------------------------------------------------------------------------------- |
| `pixelcade_get_status`           | Reachability, hardware/firmware/software versions, the frontend's selected game, Pulse state   |
| `pixelcade_list_artwork`         | The marquees in one folder (a system, `console`, `animations`, `user`): names, still/animated |
| `pixelcade_list_event_effects`   | The game event effects (shot fired, coin inserted, ...) this setup can play as overlays (needs pixelweb 8.0.26+) |
| `pixelcade_list_pulse_effects`   | Pulse effect names by category, per-game/per-system name patterns, and zone names              |
| `pixelcade_show_game_marquee`    | A game's marquee by system + ROM name; still/animated choice, optional queueing and fallback text |
| `pixelcade_show_console_marquee` | A system marquee, e.g. `snes`                                                                   |
| `pixelcade_show_current_game`    | Put back the marquee for the game selected in EmulationStation                                  |
| `pixelcade_show_default_marquee` | Pixelcade's default marquee (needs pixelweb 8.0.14+)                                            |
| `pixelcade_show_text`            | Scrolling or fixed text: color, speed, loops, 1/2/4 lines, blink, left-justify                  |
| `pixelcade_play_animation`       | One of Pixelcade's built-in animations                                                         |
| `pixelcade_play_overlay`         | A GIF played once over the marquee, which then goes back to the current game by itself (or after N seconds) |
| `pixelcade_show_widget`          | Clock (19 arcade themes), weather, stocks, sports scores, or the attract-mode playlist          |
| `pixelcade_clear_queue`          | Stop queued marquees and drop the ones still waiting, then put back the current game's marquee  |
| `pixelcade_stop_widgets`         | Stop widgets/attract mode and return to arcade mode                                            |
| `pixelcade_blank_display`        | Black screen                                                                                   |
| `pixelcade_pulse_effect`         | Run an effect on a Pulse zone (`rainbow`, `fire`, `mame_pacman`, …) with colors, speed, loops; `also_zones` runs it on up to 6 zones in one request (`/ledstrip/batch/simple`) |
| `pixelcade_pulse_fill`           | Solid color on a zone                                                                          |
| `pixelcade_pulse_clear`          | Turn off one zone (`/ledstrip/zone/<z>/clear`), or all LEDs                                    |
| `pixelcade_pulse_stop`           | End an effect in one zone (`/ledstrip/zone/<z>/stop`) or all, without turning it off           |
| `pixelcade_set_pulse_brightness` | Overall Pulse brightness, up to the server's cap                                               |

**Costly tools.** None is costly; no tool asks for confirmation. Every tool still has an authorization
tier: four are `read` (`pixelcade_get_status`, `pixelcade_list_artwork`, `pixelcade_list_event_effects`,
`pixelcade_list_pulse_effects`),
three are `power-off` (`pixelcade_blank_display`, `pixelcade_pulse_clear`, `pixelcade_pulse_stop`) and
the rest are `everyday`. A person may call all of them; an automated caller (a Cloudflare Access service token) gets `read` and
`power-off` unless `MCP_AUTOMATION_TIERS` says otherwise ([Service and Cloudflare](#service-and-cloudflare)).
A costly tool would ask the person for a yes in a prompt the model can't answer, and refuse where the app
can't show it; this server has nothing a display change can't undo, and the endpoints that would qualify
(`/arcade/write`, `/settings`, `/update/*`, `/reboot`) aren't reachable.

**The frontend drives the marquee too.** EmulationStation's Pixelcade hooks call pixelweb whenever you
scroll to a system or game, and every game launch calls `/attract/stop`. So whatever the model shows
lasts until the next frontend event. `show_current_game` restores the frontend's marquee, and
`show_default_marquee` shows the default one.

**Overlays.** `play_overlay` is the tool for showing something briefly: pixelweb plays the GIF once over
the marquee and, with `?return` (the default here), hands the marquee back to the current game itself, so
there is nothing to remember and restore (PX-OVERLAY). `return_after` sets seconds instead (1 to 60), or
`"stay"` sends no `return` and leaves the marquee blank. A second overlay replaces the first, and an
overlay plays even through a locked widget. It needs a GIF, and pixelweb answers OK without one and
plays nothing, so check first: `list_artwork kind=animated` shows which exist. `system=user` plays
your own GIFs from the cabinet's `user` folder, and `system=mameoutput` with a name from `list_event_effects` plays a game event effect (pixelweb 8.0.26+,
PX-EFFECTS-LIST). The LCD options (`color`, `lcd`, `coalesce`) are never sent.

**Locks.** `show_widget(lock=true)` sends `?nointerrupt`, which Pixelcade documents as preventing
interruption by *other API calls*, this server's included, until `stop_widgets` or a game launch.
Pixelcade's Batocera screensaver hooks do the same: the screensaver starts attract mode with
`?nointerrupt` and ends it with `/attract/stop`. So while the screensaver runs, marquee calls succeed
but change nothing (PX-ATTRACT-LOCK); `stop_widgets` releases the lock.

**Pixelcade 8.x.** Pixelweb 8 is mostly about Sidekick companion displays; the API this server uses is
unchanged. It adds `/defaultmarquee` (8.0.14, PX-DEFAULT-MARQUEE), and a companion-app setting to show
static PNG marquees only, which may override `show_game_marquee(animation="animated")`. `doctor` shows
the pixelweb version and notes when it's too old for `show_default_marquee`.

**Names:** `system` is the Batocera ROM folder name (`mame`, `fbneo`, `snes`, …) and `rom` is the file
name without its extension (`pacman`, `Super Mario World (USA)`), the same values Batocera's own hook
scripts send.

Every tool that changes the display returns the same structured result as the sibling servers:

```json
{ "pixelcade": "Arcade marquee", "outcome": "done", "detail": "Showing the text",
  "sent": ["GET /text?t=GAME%20NIGHT&c=cyan"], "warnings": [] }
```

`outcome` is `done` or `dry_run`; `sent` is the exact GET (or, in a dry run, the one it would send).

## Safety design

- **Namespace isolation.** Every tool is prefixed with `pixelcade_` to eliminate collision with other MCP servers in multi-server configurations.
- **Hardware Rate Limiting.** Commands are regulated via TokenBucket rate limiters:
  - USB serial queue protection (burst 6, refill 2/s) prevents buffer overruns on the V2 board.
  - High-draw Pulse LED protection (burst 3, refill 0.5/s) prevents thermal and current overload.
- **Network topology & PII masking.** Network URLs and IP addresses are masked (e.g. `http://x.x.x.50:8080`) in tool outputs, logs, and error messages via `mcp_shared.logsafe`.
- **A fixed set of endpoints.** Paths are built in `server.py` from constants plus validated arguments.
  Pixelweb also serves `/quit`, `/reboot`, `/shutdown`, `/arcade/write` (writes the marquee's SD card),
  `/upload`, `/settings`, `/update/*` and `/ledstrip/numpixels`; none are reachable through this server.
- **Arguments can't become other URLs.** Each model-supplied path value must be a single segment (no
  `/`, `\`, `.`/`..` or control characters) and is then percent-encoded, `/` included. Zones, colors,
  tickers and team codes are validated; effect names must match a strict pattern.
- **A Pulse brightness cap**, 128 by default. Each WS2812B LED can draw 60 mA at full white, and Pixelcade
  says the V2 board can power up to 90 LEDs itself if brightness is reduced (and warns against more than
  40 directly), and more needs an external 5V supply with a common ground. `get_status` and `doctor`
  warn when pixelweb reports more than 90 LEDs. Raise `PIXELCADE_PULSE_MAX_BRIGHTNESS` once your strips
  have their own supply. The board's thermal protection (brightness to 50% at 55 °C and 25% at 60 °C, LEDs
  off at 65 °C, recovery below 48 °C) is a backstop, not a plan, and pixelweb doesn't report the
  temperature, so the server can't see it.
- **Pixelweb has no authentication**, so anything on your LAN can already call every endpoint. Keep port
  8080 off the internet. Over HTTP, this server is the gate: Access assertions are checked on every
  request, and without Access it serves only its own machine ([Service and Cloudflare](#service-and-cloudflare)).
- **Per-tool authorization.** Every tool has a tier (`read`, `power-off`, `everyday` or `costly`), and an
  automated caller may only use the tiers in `MCP_AUTOMATION_TIERS` (default `read,power-off`). Nothing here
  is `costly`. See [Tools](#tools).
- Tools carry titles and MCP annotations (`readOnlyHint`, `destructiveHint`, `idempotentHint`,
  `openWorldHint`). Nothing is marked destructive: every display change is undone by the next one.
- Structured XML docstrings (`<use_case>` and `<important_notes>`) guide models on tool preconditions, display lifetimes, and routing.
- Errors are actionable ("pixelweb isn't answering at …", "Can't resolve batocera.local; set
  PIXELCADE_URL to the IP"), and logs go to stderr because stdout belongs to the MCP transport.

## Verification status

Every pixelweb behavior the code relies on is listed in `src/pixelcade_mcp/assumptions.py`, with its
source and how sure we are; the code cites each id where it depends on it, and
[HARDWARE_VALIDATION.md](https://github.com/SDNick484/mcp-server-pixelcade/blob/main/HARDWARE_VALIDATION.md) has the step that confirms it. *high* means documented
and used the same way by Pixelcade's own scripts; *medium* means documented only; *low* means our own
guess. Hardware results so far are from pixelweb 8.0.17 on a V2 board (2026-10-22), and for overlays and
game event effects pixelweb 8.2.0 on the same board (2026-12-05).

| Assumption | Confidence | Status |
|---|---|---|
| `PX-GET-API` | high | hardware-verified |
| `PX-INFO` | medium | hardware-verified |
| `PX-CURRENTGAME` | medium | hardware-verified |
| `PX-LISTS` | low | hardware-contradicted |
| `PX-IMAGES-LIST` | high | hardware-verified |
| `PX-REPLIES` | low | hardware-verified |
| `PX-TEXT` | medium | hardware-verified |
| `PX-QUEUE` | medium | hardware-verified |
| `PX-HOLD` | medium | hardware-verified |
| `PX-FRONTEND` | high | hardware-verified |
| `PX-WIDGETS` | medium | hardware-verified |
| `PX-ATTRACT-LOCK` | medium | hardware-verified |
| `PX-OVERLAY` | medium | hardware-verified |
| `PX-EFFECTS-LIST` | medium | hardware-verified |
| `PX-DEFAULT-MARQUEE` | low | hardware-verified |
| `PX-ZONES` | medium | simulator-only |
| `PX-ZONE-STOP` | medium | simulator-only |
| `PX-BATCH` | medium | simulator-only |
| `PX-BRIGHTNESS` | medium | simulator-only |
| `PX-POWER` | high | simulator-only |

## Examples

- [examples/home-assistant-agent-marquee](https://github.com/SDNick484/mcp-server-pixelcade/tree/main/examples/home-assistant-agent-marquee):
  Home Assistant plays a GIF over the marquee when a Claude Code session waits for you. It uses the overlay URL
  directly, without this server.

## Not yet included

- Pulse **batch zone control**, **MAX7219** 7-segment/dot-matrix displays, and **mini LCD** (`/ministats`)
  endpoints, which Pixelcade documents but this server doesn't wrap yet.
- Editing the attract-mode playlist, and OAuth-backed widgets (Spotify, Plex, YouTube, Google Calendar).
- Uploading custom artwork (`/upload`): useful, but it writes files on the arcade, so it should be opt-in.

## Development

```sh
pip install -e ".[dev]"
pytest              # validators, HTTP client, tools via an in-process MCP client, dry run, faults, CLI, stdio, HTTP + Access
ruff check . && ruff format --check .
mypy                # strict
```

Tests run against the wire-level fake pixelweb (`sim/fake_pixelweb.py`), which records each request's raw
path, so the exact percent-encoding on the wire is asserted. To poke at the tools interactively:
`npx @modelcontextprotocol/inspector mcp-server-pixelcade`.

## License

MIT. See [LICENSE](https://github.com/SDNick484/mcp-server-pixelcade/blob/main/LICENSE).
