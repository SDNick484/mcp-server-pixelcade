"""MCP tools, called through a real MCP client connected in-process.

This tests the contract the model actually sees: tools/list (names, titles,
annotations, input and output schemas), argument validation, and the exact
requests that reach pixelweb.
"""

from __future__ import annotations

import dataclasses

import pytest
from mcp import Client

from pixelcade_mcp import limits, server

pytestmark = pytest.mark.anyio

ALL_TOOLS = {
    "pixelcade_get_status",
    "pixelcade_list_artwork",
    "pixelcade_list_event_effects",
    "pixelcade_list_pulse_effects",
    "pixelcade_show_game_marquee",
    "pixelcade_show_console_marquee",
    "pixelcade_show_current_game",
    "pixelcade_clear_queue",
    "pixelcade_show_default_marquee",
    "pixelcade_show_text",
    "pixelcade_play_animation",
    "pixelcade_play_overlay",
    "pixelcade_show_widget",
    "pixelcade_stop_widgets",
    "pixelcade_blank_display",
    "pixelcade_pulse_effect",
    "pixelcade_pulse_fill",
    "pixelcade_pulse_clear",
    "pixelcade_pulse_stop",
    "pixelcade_set_pulse_brightness",
}


@pytest.fixture
async def mcp_client(settings, fake, monkeypatch):
    # The lifespan builds the client from load_settings(); swap in the fake transport and test settings.
    monkeypatch.setattr(server, "load_settings", lambda: settings)
    async with Client(server.mcp) as c:
        yield c


async def tools(c: Client) -> dict:
    return {t.name: t for t in (await c.list_tools()).tools}


def text(result) -> str:
    return result.content[0].text


async def call(c: Client, tool: str, **args):
    name = tool if tool.startswith("pixelcade_") else f"pixelcade_{tool}"
    return await c.call_tool(name, args)


# --- tools/list ----------------------------------------------------------------
async def test_tool_names(mcp_client):
    assert set(await tools(mcp_client)) == ALL_TOOLS


async def test_every_tool_has_title_description_and_annotations(mcp_client):
    for t in (await tools(mcp_client)).values():
        assert t.title and t.description, t.name
        # trim_tools drops the section tags the docstrings are written with: tools/list sends plain text.
        assert "<use_case>" not in t.description and "<important_notes>" not in t.description, t.name
        a = t.annotations
        assert a is not None and a.read_only_hint is not None and a.open_world_hint is False, t.name
        if not a.read_only_hint:
            # Every display change is undone by the next one, so nothing is destructive.
            assert a.destructive_hint is False and a.idempotent_hint is not None, t.name


async def test_read_only_tools(mcp_client):
    read_only = {n for n, t in (await tools(mcp_client)).items() if t.annotations.read_only_hint}
    assert read_only == {
        "pixelcade_get_status",
        "pixelcade_list_artwork",
        "pixelcade_list_event_effects",
        "pixelcade_list_pulse_effects",
    }


async def test_schemas_constrain_arguments(mcp_client):
    t = await tools(mcp_client)
    text_props = t["pixelcade_show_text"].input_schema["properties"]
    assert set(text_props["lines"]["enum"]) == {1, 2, 4}
    assert (text_props["text"]["maxLength"], text_props["speed"]["maximum"]) == (500, 150)
    widget = t["pixelcade_show_widget"].input_schema["properties"]["widget"]
    assert set(widget["enum"]) == {"clock", "weather", "stocks", "sports", "attract"}
    level = t["pixelcade_set_pulse_brightness"].input_schema["properties"]["level"]
    assert (level["minimum"], level["maximum"]) == (0, 255)


async def test_get_status_publishes_output_schema(mcp_client):
    schema = (await tools(mcp_client))["pixelcade_get_status"].output_schema
    assert {"reachable", "error", "current_game", "pulse", "v2_board"} <= set(schema["required"])


# --- Reading -------------------------------------------------------------------
async def test_get_status(mcp_client):
    s = (await call(mcp_client, "pixelcade_get_status")).structured_content
    assert s["reachable"] is True and s["current_game"] == {"system": "mame", "rom": "digdug"}


async def test_list_artwork_filters_and_truncates(mcp_client, fake):
    # ASSUMPTION PX-IMAGES-LIST
    r = (await call(mcp_client, "pixelcade_list_artwork", folder="mame", contains="PAC", limit=2)).structured_content
    assert r == {
        "folder": "mame",
        "total": 10,
        "matches": 3,  # pacland (pacland.png and pacland_2.png), pacman, then mspacman: starts-with first
        "artwork": [
            {"name": "pacland", "still": True, "animated": False},
            {"name": "pacman", "still": True, "animated": True},
        ],
        "truncated": True,
    }
    assert fake.posts == [("/api/images/list", '{"name":"mame"}')]


async def test_list_artwork_ranks_best_matches_first(mcp_client, fake):
    fake.folders["mame"] = ["20pacgal.png", "pacman.png", "Pac-Man (Midway).png", "mspacman.png", "pac.png"]
    r = (await call(mcp_client, "pixelcade_list_artwork", folder="mame", contains="pac")).structured_content
    assert [a["name"] for a in r["artwork"]] == ["pac", "Pac-Man (Midway)", "pacman", "20pacgal", "mspacman"]


async def test_list_artwork_no_match_says_what_was_searched(mcp_client, fake):
    r = (await call(mcp_client, "pixelcade_list_artwork", folder="mame", contains="zzzz")).structured_content
    assert r["matches"] == 0 and r["artwork"] == [] and r["total"] == 10
    assert "'zzzz'" in r["note"] and "searched all 10 names" in r["note"] and "browse" in r["note"]


async def test_list_artwork_no_match_suggests_close_names(mcp_client, fake):
    r = (await call(mcp_client, "pixelcade_list_artwork", folder="mame", contains="pacmn")).structured_content
    assert r["artwork"] == [] and "'pacman'" in r["note"]


async def test_list_artwork_match_has_no_note(mcp_client, fake):
    r = (await call(mcp_client, "pixelcade_list_artwork", folder="mame", contains="pac")).structured_content
    assert "note" not in r


async def test_list_artwork_kind_filter(mcp_client, fake):
    r = (await call(mcp_client, "pixelcade_list_artwork", folder="mame", kind="animated")).structured_content
    assert [a["name"] for a in r["artwork"]] == ["digdug", "pacman"]


async def test_list_artwork_missing_folder(mcp_client, fake):
    r = await call(mcp_client, "pixelcade_list_artwork", folder="still")
    assert r.is_error and ("has no 'still'" in text(r) or "no artwork folder named 'still'" in text(r))
    assert "/userdata" not in text(r)  # pixelweb's error names a path on the arcade; ours doesn't


@pytest.mark.parametrize("folder", ["..", "mame/../..", "a\\b"])
async def test_list_artwork_refuses_paths(mcp_client, fake, folder):
    # The folder name becomes a directory on the arcade, so it must be one plain name.
    r = await call(mcp_client, "pixelcade_list_artwork", folder=folder)
    assert r.is_error and fake.posts == []


async def test_documented_list_endpoints_are_gone(fake):
    # ASSUMPTION PX-LISTS: contradicted on pixelweb 8.0.17, and the fake answers the same way.
    from pixelcade_mcp.sim.fake_pixelweb import REMOVED_LISTS

    assert all(fake.handle(p)[0] == 404 for p in REMOVED_LISTS)


async def test_list_pulse_effects_needs_no_device(mcp_client, fake):
    r = (await call(mcp_client, "pixelcade_list_pulse_effects", category="holiday")).structured_content
    assert r["effects"] == {"holiday": ["christmas", "halloween", "valentine", "independence"]}
    assert "mame_<rom>" in r["patterns"] and "left_strip" in r["zones"]
    assert fake.requests == []


# --- The marquee ---------------------------------------------------------------
async def test_show_game_marquee(mcp_client, fake):
    r = await call(
        mcp_client, "pixelcade_show_game_marquee", system="snes", rom="Super Mario World (USA)", animation="still"
    )
    assert not r.is_error
    assert fake.last == "/arcade/stream/snes/Super%20Mario%20World%20%28USA%29?nogif"


async def test_show_game_marquee_queued_with_fallback_and_strips_off(mcp_client, fake):
    await call(
        mcp_client,
        "pixelcade_show_game_marquee",
        system="mame",
        rom="pacman",
        loops=3,
        fallback_text="PAC-MAN",
        pulse="off",
    )
    assert fake.last == "/arcade/stream/mame/pacman?t=PAC-MAN&l=3&event=FEScroll&clearstrip"


@pytest.mark.parametrize("rom", ["../../quit", "a/b", ".."])
async def test_show_game_marquee_refuses_paths(mcp_client, fake, rom):
    r = await call(mcp_client, "pixelcade_show_game_marquee", system="mame", rom=rom)
    assert r.is_error and fake.requests == []


async def test_show_console_marquee(mcp_client, fake):
    await call(mcp_client, "pixelcade_show_console_marquee", system="Atari 2600")
    assert fake.last == "/console/stream/Atari%202600"


async def test_show_current_game(mcp_client, fake):
    r = await call(mcp_client, "pixelcade_show_current_game")
    assert r.structured_content["detail"] == "Showing mame/digdug"
    assert fake.requests == ["/currentgame", "/arcade/stream/mame/digdug"]


async def test_show_current_game_after_our_own_marquee(mcp_client, fake):
    # ASSUMPTION PX-CURRENTGAME: our marquee moves /currentgame to mame%galaga, so the server must
    # remember that the frontend's was mame%digdug.
    await call(mcp_client, "pixelcade_show_game_marquee", system="mame", rom="galaga")
    assert fake.current_game == "mame%galaga"
    r = await call(mcp_client, "pixelcade_show_current_game")
    assert r.structured_content["sent"] == ["GET /arcade/stream/mame/digdug"]


async def test_show_current_game_follows_the_frontend_after_us(mcp_client, fake):
    await call(mcp_client, "pixelcade_show_game_marquee", system="mame", rom="galaga")
    fake.handle("/arcade/stream/snes/Super%20Metroid?event=FEScroll")  # the user scrolls
    r = await call(mcp_client, "pixelcade_show_current_game")
    assert r.structured_content["sent"] == ["GET /arcade/stream/snes/Super%20Metroid"]


async def test_show_current_game_restores_a_system_marquee(mcp_client, fake):
    fake.current_game = "snes%"  # the frontend's system list
    await call(mcp_client, "pixelcade_show_text", text="HI")  # text doesn't move /currentgame
    r = await call(mcp_client, "pixelcade_show_current_game")
    assert r.structured_content["sent"] == ["GET /console/stream/snes"]


async def test_show_current_game_when_only_ours_is_known(mcp_client, fake):
    fake.current_game = ""
    await call(mcp_client, "pixelcade_show_game_marquee", system="mame", rom="galaga")
    r = await call(mcp_client, "pixelcade_show_current_game")
    assert r.is_error and "the frontend's game" not in text(r) and "Scrolling in the frontend" in text(r)


async def test_show_current_game_with_nothing_shown(mcp_client, fake):
    fake.routes["/currentgame"] = (200, "")
    r = await call(mcp_client, "pixelcade_show_current_game")
    assert r.is_error and "nothing to restore" in text(r) and "show_default_marquee" in text(r)


async def test_show_text(mcp_client, fake):
    r = await call(
        mcp_client,
        "pixelcade_show_text",
        text="HIGH SCORE\n999,990",
        color="#FF6D00",
        lines=2,
        scroll="fixed",
        loops=-1,
    )
    assert not r.is_error
    # A real newline becomes pixelweb's literal backslash-n (encoded %5Cn).
    base = "/text?t=HIGH%20SCORE%5Cn999%2C990&c=ff6d00&scroll=false&lines=2"
    assert fake.requests == [base, base + "&l=99999"]  # loops=-1 is the hold pair (PX-HOLD)


async def test_show_text_forever_holds_it(mcp_client, fake):
    # ASSUMPTION PX-HOLD: l=-1 shows text once on hardware; a plain call then l=99999 holds it.
    r = (await call(mcp_client, "pixelcade_show_text", text="HELLO", loops=-1)).structured_content
    assert r["sent"] == ["GET /text?t=HELLO", "GET /text?t=HELLO&l=99999"]
    assert fake.requests == ["/text?t=HELLO", "/text?t=HELLO&l=99999"]
    assert "-1" not in "".join(fake.requests)


async def test_show_text_forever_in_a_dry_run(dry_client, fake):
    r = (await call(dry_client, "pixelcade_show_text", text="HELLO", loops=-1)).structured_content
    assert (r["outcome"], len(r["sent"]), fake.requests) == ("dry_run", 2, [])


async def test_show_text_blink_only_for_short_text(mcp_client, fake):
    assert not (await call(mcp_client, "pixelcade_show_text", text="PLAYER 1", blink_ms=500)).is_error
    r = await call(mcp_client, "pixelcade_show_text", text="INSERT COIN", blink_ms=500)
    assert r.is_error and "9 characters" in text(r)


@pytest.mark.parametrize("args", [{"text": "hi", "color": "chartreuse"}, {"text": "a\x07b"}, {"text": " \n "}])
async def test_show_text_refuses_bad_input(mcp_client, fake, args):
    r = await call(mcp_client, "pixelcade_show_text", **args)
    assert r.is_error and fake.requests == []


async def test_play_animation(mcp_client, fake):
    await call(mcp_client, "pixelcade_play_animation", name="0rain", loops=2)
    assert fake.last == "/animations/stream/0rain?l=2"


# --- Overlays and game event effects ----------------------------------------------
# ASSUMPTION PX-OVERLAY
@pytest.mark.parametrize(
    ("args", "sent"),
    [
        ({}, "/animation/overlay/mame/pacman?return"),  # the default: hand the marquee back
        ({"return_after": 5}, "/animation/overlay/mame/pacman?return=5"),
        ({"return_after": 60}, "/animation/overlay/mame/pacman?return=60"),
        ({"return_after": "stay"}, "/animation/overlay/mame/pacman"),
    ],
)
async def test_play_overlay_return_forms(mcp_client, fake, args, sent):
    r = (await call(mcp_client, "pixelcade_play_overlay", system="mame", rom="pacman", **args)).structured_content
    assert fake.last == sent and r["sent"] == [f"GET {sent}"] and r["outcome"] == "done"
    assert fake.overlays == [sent]


async def test_play_overlay_leaves_the_marquee_and_the_remembered_game_alone(mcp_client, fake):
    await call(mcp_client, "pixelcade_show_game_marquee", system="mame", rom="galaga")
    shown, requests = fake.showing, len(fake.requests)
    await call(mcp_client, "pixelcade_play_overlay", system="mame", rom="pacman")
    assert fake.showing == shown and fake.current_game == "mame%galaga"
    assert fake.requests[requests:] == ["/animation/overlay/mame/pacman?return"]  # no /currentgame read


async def test_play_overlay_encodes_names(mcp_client, fake):
    fake.folders["snes"].append("Super Mario World (USA).gif")
    await call(mcp_client, "pixelcade_play_overlay", system="snes", rom="Super Mario World (USA)")
    assert fake.last == "/animation/overlay/snes/Super%20Mario%20World%20%28USA%29?return"


async def test_play_overlay_game_event_effect(mcp_client, fake):
    await call(mcp_client, "pixelcade_play_overlay", system="mameoutput", rom="generic_shot", return_after=3)
    assert fake.last == "/animation/overlay/mameoutput/generic_shot?return=3"


async def test_play_overlay_never_sends_lcd_options(mcp_client, fake):
    await call(mcp_client, "pixelcade_play_overlay", system="mameoutput", rom="generic_shot")
    assert not {"coalesce", "color", "lcd"} & set(fake.last.partition("?")[2].replace("=", "&").split("&"))


@pytest.mark.parametrize("rom", ["../quit", "a/b", "..", "", "x\x07y"])
async def test_play_overlay_refuses_paths(mcp_client, fake, rom):
    r = await call(mcp_client, "pixelcade_play_overlay", system="mame", rom=rom)
    assert r.is_error and fake.requests == []


@pytest.mark.parametrize("system", ["mame/../quit", "..", "a\\b"])
async def test_play_overlay_refuses_bad_system(mcp_client, fake, system):
    r = await call(mcp_client, "pixelcade_play_overlay", system=system, rom="pacman")
    assert r.is_error and fake.requests == []


@pytest.mark.parametrize("return_after", [0, 61, -1, "forever", 2.5])
async def test_play_overlay_refuses_bad_return_after(mcp_client, fake, return_after):
    r = await call(mcp_client, "pixelcade_play_overlay", system="mame", rom="pacman", return_after=return_after)
    assert r.is_error and fake.requests == []


async def test_play_overlay_return_after_schema(mcp_client):
    schema = (await tools(mcp_client))["pixelcade_play_overlay"].input_schema["properties"]["return_after"]
    options = schema["anyOf"]
    assert {"type": "integer", "minimum": 1, "maximum": 60} in options and {
        "const": "stay",
        "type": "string",
    } in options


# ASSUMPTION PX-OVERLAY: pixelweb 8.2.0 answered 200 and empty for a missing GIF and a PNG-only game.
@pytest.mark.parametrize("rom", ["nosuchgame", "galaga"])  # galaga: a PNG only
async def test_play_overlay_without_a_gif_answers_ok_and_plays_nothing(mcp_client, fake, rom):
    r = await call(mcp_client, "pixelcade_play_overlay", system="mame", rom=rom)
    assert not r.is_error and r.structured_content["outcome"] == "done"
    assert fake.overlays == []


async def test_play_overlay_404_is_an_error_that_names_both_causes(mcp_client, fake):
    fake.routes["/animation/overlay/mame/pacman"] = (404, "404 page not found")
    r = await call(mcp_client, "pixelcade_play_overlay", system="mame", rom="pacman")
    assert r.is_error and "no GIF by that name" in text(r) and "too old" in text(r) and "kind='animated'" in text(r)


async def test_play_overlay_404_effect_points_at_the_effects_list(mcp_client, fake):
    fake.routes["/animation/overlay/mameoutput/nosuch"] = (404, "404 page not found")
    r = await call(mcp_client, "pixelcade_play_overlay", system="mameoutput", rom="nosuch")
    assert r.is_error and "8.0.26" in text(r) and "list_event_effects" in text(r)


async def test_play_overlay_other_errors_pass_through(mcp_client, fake):
    fake.routes["/animation/overlay/mame/pacman"] = (503, "Write in progress")
    r = await call(mcp_client, "pixelcade_play_overlay", system="mame", rom="pacman")
    assert r.is_error and "503" in text(r) and "Write in progress" in text(r)


async def test_play_overlay_dry_run(dry_client, fake):
    r = (
        await call(dry_client, "pixelcade_play_overlay", system="mame", rom="pacman", return_after=4)
    ).structured_content
    assert (r["outcome"], r["sent"]) == ("dry_run", ["GET /animation/overlay/mame/pacman?return=4"])
    assert fake.requests == []


async def test_play_overlay_is_rate_limited(mcp_client, fake, monkeypatch):
    monkeypatch.setattr(server, "marquee_bucket", limits.bucket((1.0, 0.001)))
    assert not (await call(mcp_client, "pixelcade_play_overlay", system="mame", rom="pacman")).is_error
    r = await call(mcp_client, "pixelcade_play_overlay", system="mame", rom="pacman")
    assert r.is_error and "play an overlay" in text(r)


# ASSUMPTION PX-EFFECTS-LIST
async def test_list_event_effects_defaults_to_led(mcp_client, fake):
    r = (await call(mcp_client, "pixelcade_list_event_effects")).structured_content
    assert fake.last == "/effects/list"
    assert r["total"] == 5 and r["matches"] == 4 and not r["truncated"] and "note" not in r
    assert [e["name"] for e in r["effects"]] == ["1942_explosion", "generic_shot", "racing_winner", "startup_coin1"]
    # Most rows on 8.2.0 have no event at all.
    assert r["effects"][0] == {"name": "1942_explosion", "event": None, "led": True, "lcd": False}
    assert r["effects"][1] == {"name": "generic_shot", "event": "shot fired", "led": True, "lcd": True}
    assert all("play" not in e for e in r["effects"])  # pixelweb's play path is never passed on


async def test_list_event_effects_led_only_false_adds_lcd_only(mcp_client, fake):
    r = (await call(mcp_client, "pixelcade_list_event_effects", led_only=False)).structured_content
    assert r["matches"] == 5 and "lcd_only_demo" in [e["name"] for e in r["effects"]]


async def test_list_event_effects_contains_matches_name_or_event(mcp_client, fake):
    r = (await call(mcp_client, "pixelcade_list_event_effects", contains="COIN")).structured_content
    assert [e["name"] for e in r["effects"]] == ["startup_coin1"]
    r = (await call(mcp_client, "pixelcade_list_event_effects", contains="race")).structured_content
    assert [e["name"] for e in r["effects"]] == ["racing_winner"]


async def test_list_event_effects_limit_and_empty_note(mcp_client, fake):
    r = (await call(mcp_client, "pixelcade_list_event_effects", limit=1)).structured_content
    assert (r["matches"], len(r["effects"]), r["truncated"]) == (4, 1, True)
    r = (await call(mcp_client, "pixelcade_list_event_effects", contains="demo")).structured_content
    assert r["effects"] == [] and "led_only=false" in r["note"] and "'demo'" in r["note"]


async def test_list_event_effects_on_old_pixelweb_says_what_to_do(mcp_client, fake):
    fake.routes["/effects/list"] = (404, "404 page not found")
    r = await call(mcp_client, "pixelcade_list_event_effects")
    assert r.is_error and "8.0.26" in text(r) and "play_overlay" in text(r) and "list_artwork" in text(r)


async def test_list_event_effects_other_errors_pass_through(mcp_client, fake):
    fake.routes["/effects/list"] = (500, "boom")
    r = await call(mcp_client, "pixelcade_list_event_effects")
    assert r.is_error and "500" in text(r)


# --- Widgets -------------------------------------------------------------------
async def test_themed_clock(mcp_client, fake):
    await call(mcp_client, "pixelcade_show_widget", widget="clock", clock_style="pacman", lock=True)
    assert fake.last == "/clock?nointerrupt&clockType=pacman&12h=true"


async def test_sports_and_stocks(mcp_client, fake):
    await call(mcp_client, "pixelcade_show_widget", widget="sports", league="nfl", teams="sf, gb")
    assert fake.last == "/sports/nfl?teams=SF%2CGB"
    await call(mcp_client, "pixelcade_show_widget", widget="stocks", tickers="aapl,btc-usd")
    assert fake.last == "/stocks?tickers=AAPL%2CBTC-USD"


async def test_widget_rejects_parameters_for_another_widget(mcp_client, fake):
    r = await call(mcp_client, "pixelcade_show_widget", widget="clock", location="94520")
    assert r.is_error and "location doesn't apply to the clock widget" in text(r)
    assert fake.requests == []


async def test_stop_widgets_and_blank(mcp_client, fake):
    r = (await call(mcp_client, "pixelcade_stop_widgets")).structured_content
    # ASSUMPTION PX-REPLIES: 8.2.0 answers /attract/stop with a body, which the detail passes on.
    assert r["detail"] == 'Stopped widgets (pixelweb: {"status":"stopped","stopped":["widgets"]})'
    await call(mcp_client, "pixelcade_blank_display")
    # A marquee reads /currentgame first, to remember the frontend's (PX-CURRENTGAME).
    assert fake.requests == ["/attract/stop", "/currentgame", "/arcade/stream/black/dummy"]


# --- Pulse ---------------------------------------------------------------------
async def test_pulse_effect(mcp_client, fake):
    r = await call(
        mcp_client, "pixelcade_pulse_effect", zone="Left_Strip", effect="fire", color="orange", speed=150, intensity=100
    )
    assert not r.is_error
    assert fake.last == "/ledstrip/zone/left_strip/effect/fire?r=255&g=109&b=0&speed=150&intensity=100"


async def test_pulse_effect_with_spaces_in_the_name(mcp_client, fake):
    await call(mcp_client, "pixelcade_pulse_effect", zone="3", effect="atari2600_Haunted House (USA)")
    assert fake.last == "/ledstrip/zone/3/effect/atari2600_Haunted%20House%20%28USA%29"


# ASSUMPTION PX-BATCH: two or more zones go to /ledstrip/batch/simple, one zone to the single-zone path.
async def test_pulse_effect_batch_path_and_query(mcp_client, fake):
    r = await call(
        mcp_client,
        "pixelcade_pulse_effect",
        zone="Left_Strip",
        also_zones=["right_strip", "07"],
        effect="chase",
        color="cyan",
        speed=60,
        loops=3,
        intensity=100,
        duration_s=30,
        reverse=True,
    )
    assert not r.is_error
    assert fake.last == (
        "/ledstrip/batch/simple?zones=left_strip%2Cright_strip%2C7&effect=chase"
        "&r=0&g=255&b=255&speed=60&intensity=100&loops=3&duration=30&reverse=true"
    )
    assert r.structured_content["sent"] == ["GET " + fake.last]
    assert fake.batches[-1]["zones"] == "left_strip,right_strip,7" and fake.batches[-1]["effect"] == "chase"


async def test_pulse_effect_batch_effect_is_a_query_value_with_the_same_validation(mcp_client, fake):
    await call(mcp_client, "pixelcade_pulse_effect", zone="0", also_zones=["1"], effect="atari2600_Haunted House (USA)")
    assert fake.last == "/ledstrip/batch/simple?zones=0%2C1&effect=atari2600_Haunted%20House%20%28USA%29"
    assert fake.batches[-1]["effect"] == "atari2600_Haunted House (USA)"
    for bad in ("../quit", "a&zones=9", "x/y", "", "a" * 81):
        for extra in (None, ["1"]):
            r = await call(mcp_client, "pixelcade_pulse_effect", zone="0", also_zones=extra, effect=bad)
            assert r.is_error, (bad, extra)
    assert len(fake.requests) == 1


async def test_pulse_effect_one_zone_is_unchanged_on_the_wire(mcp_client, fake):
    await call(mcp_client, "pixelcade_pulse_effect", zone="left_strip", also_zones=[], effect="rainbow", speed=100)
    await call(mcp_client, "pixelcade_pulse_effect", zone="left_strip", also_zones=None, effect="rainbow")
    assert fake.requests == [
        "/ledstrip/zone/left_strip/effect/rainbow?speed=100",
        "/ledstrip/zone/left_strip/effect/rainbow",
    ]
    assert fake.batches == []


async def test_pulse_effect_batch_respects_the_brightness_cap(mcp_client, fake):
    r = await call(mcp_client, "pixelcade_pulse_effect", zone="0", also_zones=["1"], effect="rainbow", intensity=129)
    assert r.is_error and "limit of 128" in text(r) and fake.requests == []
    r = await call(mcp_client, "pixelcade_pulse_effect", zone="0", also_zones=["1"], effect="rainbow", intensity=128)
    assert not r.is_error and fake.last.endswith("&intensity=128")


async def test_pulse_effect_batch_refuses_color2(mcp_client, fake):
    r = await call(mcp_client, "pixelcade_pulse_effect", zone="0", also_zones=["1"], effect="chase", color2="red")
    assert r.is_error and "color2 only works on one zone" in text(r) and fake.requests == []
    # One zone still takes it.
    r = await call(mcp_client, "pixelcade_pulse_effect", zone="0", effect="chase", color2="red")
    assert not r.is_error and fake.last == "/ledstrip/zone/0/effect/chase?r2=255&g2=0&b2=0"


@pytest.mark.parametrize(
    ("zone", "also"),
    [
        ("left_strip", ["left_strip"]),
        ("left_strip", ["Right_Strip", " LEFT_STRIP "]),
        ("3", ["03"]),
        ("0", ["1", "2", "1"]),
    ],
)
async def test_pulse_effect_batch_refuses_duplicates(mcp_client, fake, zone, also):
    r = await call(mcp_client, "pixelcade_pulse_effect", zone=zone, also_zones=also, effect="fire")
    assert r.is_error and "more than once" in text(r) and fake.requests == []


@pytest.mark.parametrize("also", [["top"], ["36"], ["all"], ["../quit"], [""], ["left_strip,right_strip"], ["1", "99"]])
async def test_pulse_effect_batch_refuses_bad_zones(mcp_client, fake, also):
    r = await call(mcp_client, "pixelcade_pulse_effect", zone="0", also_zones=also, effect="fire")
    assert r.is_error and fake.requests == []


async def test_pulse_effect_batch_is_bounded(mcp_client, fake):
    six = [str(i) for i in range(server.MAX_BATCH_ZONES)]
    r = await call(mcp_client, "pixelcade_pulse_effect", zone=six[0], also_zones=six[1:], effect="fire")
    assert not r.is_error and fake.batches[-1]["zones"] == ",".join(six)
    r = await call(mcp_client, "pixelcade_pulse_effect", zone="0", also_zones=[*six[1:], "9"], effect="fire")
    assert r.is_error and len(fake.batches) == 1
    props = (await tools(mcp_client))["pixelcade_pulse_effect"].input_schema["properties"]
    assert "zone" in (await tools(mcp_client))["pixelcade_pulse_effect"].input_schema["required"]
    assert props["also_zones"]["maxItems"] == server.MAX_BATCH_ZONES - 1


async def test_pulse_effect_batch_costs_one_rate_limit_token(mcp_client, sim_clock, fake):
    for _ in range(int(limits.PULSE[0])):
        assert not (await call(mcp_client, "pulse_effect", zone="0", also_zones=["1", "2"], effect="fire")).is_error
    r = await call(mcp_client, "pulse_effect", zone="0", also_zones=["1"], effect="fire")
    assert r.is_error and "run a Pulse effect" in text(r)


async def test_pulse_effect_batch_dry_run(dry_client, fake):
    r = (await call(dry_client, "pixelcade_pulse_effect", zone="0", also_zones=["1"], effect="fire")).structured_content
    assert r["outcome"] == "dry_run" and r["sent"] == ["GET /ledstrip/batch/simple?zones=0%2C1&effect=fire"]
    assert fake.batches == [] and "/ledstrip/batch/simple" not in " ".join(fake.requests)


async def test_brightness_cap(mcp_client, fake):
    r = await call(mcp_client, "pixelcade_set_pulse_brightness", level=200)
    assert r.is_error and "limit of 128" in text(r) and "PIXELCADE_PULSE_MAX_BRIGHTNESS" in text(r)
    r = await call(mcp_client, "pixelcade_pulse_effect", zone="left_strip", effect="rainbow", intensity=255)
    assert r.is_error
    assert fake.requests == []
    await call(mcp_client, "pixelcade_set_pulse_brightness", level=128)
    assert fake.last == "/ledstrip/brightness/128"


async def test_pulse_fill_and_clear(mcp_client, fake):
    await call(mcp_client, "pixelcade_pulse_fill", zone="right_speaker_ring", color="blue")
    await call(mcp_client, "pixelcade_pulse_clear", zone="right_speaker_ring")
    await call(mcp_client, "pixelcade_pulse_clear")
    assert fake.requests == [
        "/ledstrip/zone/right_speaker_ring/flood?r=0&g=0&b=255",
        "/ledstrip/zone/right_speaker_ring/clear",  # ASSUMPTION PX-ZONES: the zone/ form
        "/ledstrip/clear",
    ]
    assert fake.cleared == ["right_speaker_ring", None]


async def test_pulse_clear_by_zone_number(mcp_client, fake):
    await call(mcp_client, "pixelcade_pulse_clear", zone="07")
    assert fake.requests == ["/ledstrip/zone/7/clear"]


async def test_pulse_stop_one_zone_and_all_zones(mcp_client, fake):
    # ASSUMPTION PX-ZONE-STOP: /ledstrip/zone/<z>/stop, and the server's own "all" when no zone is given.
    r = (await call(mcp_client, "pixelcade_pulse_stop", zone="Left_Strip")).structured_content
    assert r["outcome"] == "done" and r["sent"] == ["GET /ledstrip/zone/left_strip/stop"]
    await call(mcp_client, "pixelcade_pulse_stop", zone="07")
    r = (await call(mcp_client, "pixelcade_pulse_stop")).structured_content
    assert r["sent"] == ["GET /ledstrip/zone/all/stop"] and r["detail"] == "Stopped effects on all zones"
    assert fake.requests == [
        "/ledstrip/zone/left_strip/stop",
        "/ledstrip/zone/7/stop",
        "/ledstrip/zone/all/stop",
    ]
    assert fake.stopped == ["left_strip", "7", "all"]
    assert fake.cleared == []  # a stop is not a clear: it never turns the zone off


@pytest.mark.parametrize("zone", ["all", "ALL", " all ", "99", "../quit", "left_strip/../all", "top", ""])
async def test_pulse_stop_refuses_what_is_not_a_zone(mcp_client, fake, zone):
    # "all" is the server's constant for no zone; it is never accepted as a caller's value.
    r = await call(mcp_client, "pixelcade_pulse_stop", zone=zone)
    assert r.is_error and fake.requests == []


async def test_pulse_stop_and_clear_point_at_each_other(mcp_client):
    t = await tools(mcp_client)
    assert "pixelcade_pulse_clear" in t["pixelcade_pulse_stop"].description
    assert "pixelcade_pulse_stop" in t["pixelcade_pulse_clear"].description


def test_pulse_stop_has_clears_tier():
    from pixelcade_mcp.remote import TIER_ATTR  # noqa: PLC0415

    stop, clear = (getattr(f, TIER_ATTR) for f in (server.pixelcade_pulse_stop, server.pixelcade_pulse_clear))
    assert stop == clear and stop.resolve({}) == "power-off"


async def test_pulse_stop_shares_the_pulse_rate_limit(mcp_client, sim_clock, fake):
    for _ in range(int(limits.PULSE[0])):
        assert not (await call(mcp_client, "pulse_stop")).is_error
    r = await call(mcp_client, "pulse_stop")
    assert r.is_error and "stop a Pulse effect" in text(r)


@pytest.mark.parametrize("zone", ["99", "../quit", "top"])
async def test_pulse_refuses_unknown_zones(mcp_client, fake, zone):
    r = await call(mcp_client, "pixelcade_pulse_fill", zone=zone, color="red")
    assert r.is_error and fake.requests == []


# --- Unreachable ---------------------------------------------------------------
async def test_unreachable_pixelweb_explains_itself(settings, monkeypatch):
    monkeypatch.setattr(server, "load_settings", lambda: dataclasses.replace(settings, url="http://127.0.0.1:9"))
    async with Client(server.mcp) as c:
        r = await c.call_tool("pixelcade_show_text", {"text": "hi"})
        assert r.is_error and "pixelweb isn't answering at http://127.0.0.1:9" in text(r)
        s = (await c.call_tool("pixelcade_get_status", {})).structured_content
        assert s["reachable"] is False


# --- ActionResult and dry run ------------------------------------------------------------------
ACTIONS = {
    "pixelcade_show_game_marquee",
    "pixelcade_show_console_marquee",
    "pixelcade_show_current_game",
    "pixelcade_clear_queue",
    "pixelcade_show_default_marquee",
    "pixelcade_show_text",
    "pixelcade_play_animation",
    "pixelcade_play_overlay",
    "pixelcade_show_widget",
    "pixelcade_stop_widgets",
    "pixelcade_blank_display",
    "pixelcade_pulse_effect",
    "pixelcade_pulse_fill",
    "pixelcade_pulse_clear",
    "pixelcade_pulse_stop",
    "pixelcade_set_pulse_brightness",
}


async def test_every_action_returns_an_action_result(mcp_client):
    t = await tools(mcp_client)
    reads = {
        "pixelcade_get_status",
        "pixelcade_list_artwork",
        "pixelcade_list_event_effects",
        "pixelcade_list_pulse_effects",
    }
    assert ACTIONS | reads == set(t)
    for name in ACTIONS:
        assert set(t[name].output_schema["required"]) == {"pixelcade", "outcome", "detail", "sent", "warnings"}, name


async def test_action_result(mcp_client, fake):
    r = (await call(mcp_client, "pixelcade_show_text", text="HI", color="green")).structured_content
    assert r == {
        "pixelcade": "Test marquee",
        "outcome": "done",
        "detail": "Showing the text",
        "sent": ["GET /text?t=HI&c=green"],
        "warnings": [],
    }


@pytest.fixture
async def dry_client(settings, monkeypatch):
    monkeypatch.setattr(server, "load_settings", lambda: dataclasses.replace(settings, dry_run=True))
    async with Client(server.mcp) as c:
        yield c


async def test_dry_run_reads_but_sends_nothing(dry_client, fake):
    assert (await call(dry_client, "pixelcade_get_status")).structured_content["dry_run"] is True
    r = (await call(dry_client, "pixelcade_show_game_marquee", system="mame", rom="galaga")).structured_content
    assert (r["outcome"], r["sent"]) == ("dry_run", ["GET /arcade/stream/mame/galaga"])
    assert r["detail"].startswith("DRY RUN, nothing sent:")
    for tool, args in [
        ("pixelcade_show_text", {"text": "x"}),
        ("pixelcade_show_console_marquee", {"system": "snes"}),
        ("pixelcade_show_current_game", {}),
        ("pixelcade_clear_queue", {}),
        ("pixelcade_play_animation", {"name": "0rain"}),
        ("pixelcade_play_overlay", {"system": "mame", "rom": "pacman"}),
        ("pixelcade_show_widget", {"widget": "clock"}),
        ("pixelcade_stop_widgets", {}),
        ("pixelcade_blank_display", {}),
        ("pixelcade_show_default_marquee", {}),
        ("pixelcade_pulse_effect", {"zone": "left_strip", "effect": "fire"}),
        ("pixelcade_pulse_fill", {"zone": "0", "color": "red"}),
        ("pixelcade_pulse_clear", {}),
        ("pixelcade_pulse_stop", {}),
        ("pixelcade_pulse_stop", {"zone": "left_strip"}),
        ("pixelcade_set_pulse_brightness", {"level": 10}),
    ]:  # fmt: skip
        assert (await call(dry_client, tool, **args)).structured_content["outcome"] == "dry_run", tool
    reads = {"/info", "/currentgame", "/ledstrip/getbrightness"}
    assert [p for p in fake.requests if p.split("?")[0] not in reads] == []


# --- Faults ------------------------------------------------------------------------------------
async def test_slow_pixelweb_times_out_with_advice(mcp_client, fake):
    fake.slow_s = 2.5  # longer than the 2 s test timeout
    r = await call(mcp_client, "pixelcade_blank_display")
    assert r.is_error and "didn't answer within 2s" in text(r)


async def test_dropped_connection_is_an_error_not_a_crash(mcp_client, fake):
    fake.drop = True
    r = await call(mcp_client, "pixelcade_stop_widgets")
    assert r.is_error and "pixelweb" in text(r)


async def test_unknown_endpoint_suggests_updating(mcp_client, fake):
    # ASSUMPTION PX-REPLIES: an older pixelweb without an endpoint answers 404
    fake.routes["/attract/stop"] = (404, "404 page not found")
    r = await call(mcp_client, "pixelcade_stop_widgets")
    assert r.is_error and "updating" in text(r)


# --- Masking & Suggestions -----------------------------------------------------------------
async def test_masked_url_in_get_status(settings, monkeypatch):
    monkeypatch.setattr(server, "load_settings", lambda: dataclasses.replace(settings, url="http://192.0.2.50:8080"))
    async with Client(server.mcp) as c:
        s = (await c.call_tool("pixelcade_get_status", {})).structured_content
        assert s["url"] == "http://x.x.x.50:8080"


async def test_list_artwork_unknown_folder_suggestions(mcp_client, fake):
    r = await call(mcp_client, "pixelcade_list_artwork", folder="snes9x")
    assert r.is_error
    assert "'snes'" in text(r)


# --- Rate limits (limits.py, server._throttle) ---------------------------------------------------
@pytest.fixture
def sim_clock(mcp_client, monkeypatch):
    """Move the three buckets onto a clock the test advances by hand, starting full.

    Depends on mcp_client so the lifespan has already built the real buckets; these replace them for the test.
    The returned list holds the current time in seconds.
    """
    now = [0.0]

    def clock() -> float:
        return now[0]

    monkeypatch.setattr(server, "marquee_bucket", limits.bucket(limits.MARQUEE, clock=clock))
    monkeypatch.setattr(server, "pulse_bucket", limits.bucket(limits.PULSE, clock=clock))
    monkeypatch.setattr(server, "widget_bucket", limits.bucket(limits.WIDGET, clock=clock))
    return now


async def test_text_burst_is_capped_then_refused_before_any_request(mcp_client, sim_clock, fake):
    for _ in range(int(limits.MARQUEE[0])):
        assert not (await call(mcp_client, "show_text", text="HI")).is_error
    sent_so_far = list(fake.requests)
    r = await call(mcp_client, "show_text", text="HI")
    assert r.is_error and "Rate limit" in text(r) and "show text on the marquee" in text(r)
    assert fake.requests == sent_so_far  # the refused call reached pixelweb not at all


async def test_held_text_spends_one_token_not_two(mcp_client, sim_clock, fake):
    # loops=-1 sends two GETs (PX-HOLD), but it is one action, so one token.
    assert not (await call(mcp_client, "show_text", text="HOLD", loops=-1)).is_error
    assert len(fake.requests) == 2
    assert server.marquee_bucket.tokens == limits.MARQUEE[0] - 1


async def test_pulse_burst_is_capped_and_does_not_touch_the_marquee_bucket(mcp_client, sim_clock, fake):
    for _ in range(int(limits.PULSE[0])):
        assert not (await call(mcp_client, "pulse_effect", zone="left_strip", effect="fire")).is_error
    sent_so_far = list(fake.requests)
    r = await call(mcp_client, "pulse_effect", zone="left_strip", effect="fire")
    assert r.is_error and "run a Pulse effect" in text(r)
    assert fake.requests == sent_so_far
    # The LED burst left the marquee bucket alone: text still goes through.
    assert not (await call(mcp_client, "show_text", text="STILL FINE")).is_error


async def test_refill_follows_the_clock_and_never_exceeds_the_burst(mcp_client, sim_clock, fake):
    for _ in range(int(limits.MARQUEE[0])):
        await call(mcp_client, "show_text", text="HI")
    r = await call(mcp_client, "show_text", text="HI")
    # One token at 2 a second is 0.5 s away; the message rounds the wait up to a whole second.
    assert r.is_error and "try again in 1s" in text(r)

    sim_clock[0] += 0.5  # exactly one token refills
    assert not (await call(mcp_client, "show_text", text="HI")).is_error
    assert (await call(mcp_client, "show_text", text="HI")).is_error

    sim_clock[0] += 3600  # an hour idle refills to the burst, and no further
    for _ in range(int(limits.MARQUEE[0])):
        assert not (await call(mcp_client, "show_text", text="HI")).is_error
    assert (await call(mcp_client, "show_text", text="HI")).is_error


async def test_widget_bucket_is_shared_by_show_and_stop(mcp_client, sim_clock, fake):
    for _ in range(int(limits.WIDGET[0])):
        assert not (await call(mcp_client, "show_widget", widget="clock")).is_error
    r = await call(mcp_client, "stop_widgets")
    assert r.is_error and "stop widgets" in text(r)

    sim_clock[0] += 2.0  # 0.5 a second: one token
    before = list(fake.requests)
    assert not (await call(mcp_client, "stop_widgets")).is_error
    assert fake.requests[len(before) :] == ["/attract/stop"]


async def test_refused_restore_makes_no_currentgame_read(mcp_client, sim_clock, fake):
    # Each blank_display is one token (two GETs: the /currentgame read and the stream).
    for _ in range(int(limits.MARQUEE[0])):
        assert not (await call(mcp_client, "blank_display")).is_error
    sent_so_far = list(fake.requests)
    r = await call(mcp_client, "show_current_game")
    assert r.is_error and "Rate limit" in text(r)
    assert fake.requests == sent_so_far  # no /currentgame read either


async def test_every_session_starts_with_full_buckets(settings, fake, monkeypatch):
    monkeypatch.setattr(server, "load_settings", lambda: settings)
    async with server.lifespan(server.mcp):
        server.marquee_bucket.take(limits.MARQUEE[0])  # drain it
        assert server.marquee_bucket.tokens < 1
    async with server.lifespan(server.mcp):
        assert server.marquee_bucket.tokens == limits.MARQUEE[0]
        assert server.pulse_bucket.tokens == limits.PULSE[0]
        assert server.widget_bucket.tokens == limits.WIDGET[0]


# --- clear_queue ---------------------------------------------------------------------------------
async def test_clear_queue_stops_then_restores_the_frontend(mcp_client, fake):
    await call(mcp_client, "show_game_marquee", system="mame", rom="galaga")
    fake.handle("/arcade/stream/snes/Super%20Metroid?event=FEScroll")  # the user scrolls
    before = len(fake.requests)
    r = (await call(mcp_client, "clear_queue")).structured_content
    assert r["outcome"] == "done" and r["warnings"] == []
    assert r["sent"] == ["GET /attract/stop", "GET /arcade/stream/snes/Super%20Metroid"]
    assert fake.requests[before:] == ["/attract/stop", "/currentgame", "/arcade/stream/snes/Super%20Metroid"]


async def test_clear_queue_without_restore_only_stops(mcp_client, fake):
    r = (await call(mcp_client, "clear_queue", restore_current=False)).structured_content
    assert (r["sent"], fake.requests) == (["GET /attract/stop"], ["/attract/stop"])


async def test_clear_queue_with_no_frontend_game_still_clears(mcp_client, fake):
    fake.routes["/currentgame"] = (200, "")
    r = (await call(mcp_client, "clear_queue")).structured_content
    assert r["outcome"] == "done" and r["sent"] == ["GET /attract/stop"]
    assert len(r["warnings"]) == 1 and "nothing to restore" in r["warnings"][0]


async def test_clear_queue_spends_one_token_even_when_it_restores(mcp_client, sim_clock, fake):
    await call(mcp_client, "show_game_marquee", system="mame", rom="galaga")  # one token
    fake.handle("/arcade/stream/snes/Super%20Metroid?event=FEScroll")
    before = server.marquee_bucket.tokens
    assert not (await call(mcp_client, "clear_queue")).is_error
    assert server.marquee_bucket.tokens == before - 1  # not two: the restore doesn't throttle again


async def test_refused_clear_queue_sends_nothing(mcp_client, sim_clock, fake):
    for _ in range(int(limits.MARQUEE[0])):
        await call(mcp_client, "blank_display")
    before = list(fake.requests)
    r = await call(mcp_client, "clear_queue")
    assert r.is_error and "clear the queue" in text(r)
    assert fake.requests == before
