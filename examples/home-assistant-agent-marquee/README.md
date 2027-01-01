# Agent marquee with Home Assistant

When one of your Claude Code sessions stops and needs you, the Pixelcade marquee plays a short animation, then
goes back to what it was showing.

```
vigil hub  <--every 10 s--  Home Assistant  --one GET-->  pixelweb on the cabinet
(which sessions wait)       (decides)                     (plays the GIF once)
```

This doesn't use the MCP server: a doorbell needs no model. Home Assistant asks
[vigil](https://github.com/SDNick484/vigil) which sessions wait, and sends pixelweb the same URL that
`pixelcade_play_overlay` sends. It is an overlay and not text because an overlay hands the marquee back by itself and
plays during the cabinet's screensaver, which blocks everything else (`PX-OVERLAY` and `PX-ATTRACT-LOCK` in the main
README).

| File | What it is |
| --- | --- |
| `agent_marquee.yaml` | A Home Assistant package: the sensors and the command that plays a GIF |
| `automation.yaml` | When to play, and which GIF |
| `secrets.example.yaml` | The addresses and the token the package needs |
| `samples/` | Saved hub answers (made up), used by `tests/test_agent_marquee_example.py` |
| `gifs/` | The three GIFs the automation plays (see [GIFs](#gifs)) |
| `make_gifs.py` | Draws the GIFs |

## What counts

A session waits when it has not ended and the newest thing the hub knows is that it waits for a **permission** or an
**answer to a question**. A finished turn (`reply`) doesn't count, and neither does a machine the hub has stopped
hearing from.

- A new wait plays once it has lasted 20 seconds, so a prompt you answer right away stays quiet. With the 10-second
  poll that is 20 to 30 seconds after the hub knows. For the same reason, one you answer just before the 20 seconds
  are up can still play once.
- While anything still waits, it plays again every 15 minutes.
- It plays only when the office light is on or a game is running, and only while the helper is on.
- When the hub comes back after an outage with the same sessions waiting, nothing plays.
- When the cabinet is off, the request gives up after 5 seconds and isn't repeated. Home Assistant writes a line in
  its log, and nothing else happens.

## Set it up

You need a vigil hub that your machines send live events to: `fleet` in `http://127.0.0.1:7787/api/v1/health` on each
machine must not be null. Without it the hub can be 15 minutes behind.

1. **Token.** In Cloudflare Zero Trust, create an Access service token and allow it on the hub's application with a
   policy whose action is *Service Auth*. In vigil's config on the hub, give it the read scope, then restart vigil:

   ```toml
   [[server.access.service_tokens]]
   client_id = "REPLACE_ME.access"
   scope = "read"
   ```

2. **Package.** Home Assistant reads packages only if `/config/configuration.yaml` says so:

   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```

   Copy `agent_marquee.yaml` to `/config/packages/`, and add the four lines of `secrets.example.yaml`, with your
   values, to `/config/secrets.yaml`.
3. **GIFs.** Copy the three GIFs to the cabinet's `user` folder (see [GIFs](#gifs)).
4. **Helpers.** Under Settings > Devices & services > Helpers, create a toggle named `Agent marquee`, and a timer
   named `Agent marquee reminder` of 15 minutes with *Restore* on.
5. **Automation.** Create an empty automation, choose *Edit in YAML*, and paste `automation.yaml`. Change
   `light.office_lights` and `binary_sensor.batocera_playing` to entities of your own.
6. Check the configuration under Developer tools, then **restart** Home Assistant. A reload isn't enough the first
   time, because `rest` and `rest_command` aren't loaded yet. Turn the toggle on.

## GIFs

The automation plays `agent-waiting-N` from pixelweb's `user` folder, where N is the number of waiting sessions, at
most 3. Each GIF is 128x32 and lasts 10 seconds (100 frames of 100 ms; 3.5 seconds turned out too short on the real
marquee): the count drops in on the left, a cyan `WAITING` slides in from the right, a magenta chase-light border runs
around the edge, and the count flashes white twice every 2.4 seconds. The count's color rises with urgency:

| File | Count | Color |
| --- | --- | --- |
| `gifs/agent-waiting-1.gif` | `1` | yellow |
| `gifs/agent-waiting-2.gif` | `2` | orange |
| `gifs/agent-waiting-3.gif` | `3+` | red |

They are original pixel art, drawn by `make_gifs.py` from a hand-drawn 5x7 font. To change them, edit the script and
regenerate them (it needs Pillow):

```sh
python3 make_gifs.py gifs
```

`--preview` also writes LED-style previews (`agent-waiting-N-preview.gif` and `agent-waiting-N-still.png`) for
looking at on a computer; don't copy those to the cabinet.

Copy the GIFs to the cabinet's `user` folder, with your cabinet's address in place of `<arcade>`:

```sh
scp gifs/agent-waiting-*.gif root@<arcade>:/userdata/system/pixelcade/user/
```

## Why it is built this way

- **Two sensors from one request.** The count picks the GIF. The signature, the short ids of the waiting sessions,
  shows that a new session waits when another was answered at the same moment and the count stayed the same.
- **`availability` on both.** Home Assistant doesn't look at the HTTP status. When the token expires, Cloudflare
  answers 200 with a login page, and without this check that would read as "nothing waits".
- **A third sensor keeps the last good signature.** The automation listens to that one. "Unavailable" never reaches
  it, so an outage can't look like a new wait, and a restart of Home Assistant can't either.
- **`stop`, not `condition`, inside `choose`.** A failed condition there ends only its own branch, and the run goes
  on to play.
