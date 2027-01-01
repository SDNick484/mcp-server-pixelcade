"""examples/home-assistant-agent-marquee: its templates against saved vigil answers, its URL against the fake pixelweb.

Home Assistant renders templates with Jinja2, and these use nothing that Home Assistant adds, so plain Jinja2 gives
the same answers. The automation itself needs a real Home Assistant.
"""

from __future__ import annotations

import json
import re
import struct
import urllib.request
from pathlib import Path
from typing import Any

import jinja2
import pytest
import yaml

EXAMPLE = Path(__file__).parent.parent / "examples" / "home-assistant-agent-marquee"
SAMPLES = {path.stem: json.loads(path.read_text()) for path in (EXAMPLE / "samples").glob("*.json")}


class HomeAssistantLoader(yaml.SafeLoader):
    """YAML with Home Assistant's `!secret name`, read as the example's own secrets."""


def _secret(loader: yaml.Loader, node: yaml.Node) -> Any:
    return SECRETS[node.value]


HomeAssistantLoader.add_constructor("!secret", _secret)
SECRETS = yaml.safe_load((EXAMPLE / "secrets.example.yaml").read_text())
PACKAGE = yaml.load((EXAMPLE / "agent_marquee.yaml").read_text(), HomeAssistantLoader)
AUTOMATION = yaml.safe_load((EXAMPLE / "automation.yaml").read_text())
WAITING, SIGNATURE = PACKAGE["rest"][0]["sensor"]


def render(template: str, **variables: Any) -> str:
    return jinja2.Environment(undefined=jinja2.StrictUndefined).from_string(template).render(**variables).strip()


@pytest.mark.parametrize(
    ("sample", "count", "signature"),
    [
        ("nothing_waiting", "0", "clear"),
        ("one_question", "1", "0a1b2c3d"),
        ("one_permission", "1", "0a1b2c3d"),
        ("reply_only", "0", "clear"),
        ("silent_machine", "0", "clear"),
        ("four_waiting", "4", "0a1b2c3d 5c4d3e2f 77aa88bb 9f8e7d6c"),
        ("empty_lanes", "0", "clear"),
    ],
)
def test_sensors(sample, count, signature):
    answer = SAMPLES[sample]
    assert render(WAITING["availability"], value_json=answer) == "True"
    assert render(WAITING["value_template"], value_json=answer) == count
    assert render(SIGNATURE["value_template"], value_json=answer) == signature


@pytest.mark.parametrize("answer", [{}, {"value_json": {"detail": "This needs another scope."}}])
def test_an_answer_without_lanes_is_unavailable_and_not_nothing_waiting(answer):
    """A login page is not JSON (Home Assistant then sets no value_json); a refusal is JSON without lanes."""
    for sensor in (WAITING, SIGNATURE):
        assert render(sensor["availability"], **answer) == "False"


def test_the_signature_fits_in_a_state():
    lane = SAMPLES["one_question"]["lanes"][0]
    lanes = [{**lane, "run": f"{n:08x}-0000-4000-8000-000000000000"} for n in range(60)]
    answer = {**SAMPLES["one_question"], "lanes": lanes}
    assert render(WAITING["value_template"], value_json=answer) == "60"
    assert len(render(SIGNATURE["value_template"], value_json=answer)) == 251


@pytest.mark.parametrize("screensaver", [False, True])
def test_the_command_plays_an_overlay_and_leaves_the_marquee_alone(fake, screensaver):
    gif = "agent-waiting-2"
    fake.folders = {**fake.folders, "user": [f"{gif}.gif"]}
    if screensaver:
        fake.screensaver()
    before = fake.current_game
    url = render(PACKAGE["rest_command"]["agent_marquee_play"]["url"], gif=gif)
    path = re.sub(r"^http://[^/]+", "", url)
    with urllib.request.urlopen(fake.url + path, timeout=5) as response:
        assert response.status == 200
    assert fake.overlays == ["/animation/overlay/user/agent-waiting-2?return"]
    assert fake.current_game == before


@pytest.mark.parametrize("count", [1, 2, 3])
def test_the_gifs_fit_the_marquee_and_last_3_to_4_seconds(count):
    """Read by hand, so the tests need no Pillow: the header has the size, each frame's control block its delay."""
    data = (EXAMPLE / "gifs" / f"agent-waiting-{count}.gif").read_bytes()
    assert data[:6] == b"GIF89a"
    assert struct.unpack("<HH", data[6:10]) == (128, 32)
    delays = [struct.unpack("<H", m[1])[0] for m in re.finditer(rb"\x21\xf9\x04.(..).\x00", data, re.DOTALL)]
    assert len(delays) > 20
    assert 3 <= sum(delays) / 100 <= 4


@pytest.mark.parametrize(
    ("waiting", "gif"), [(1, "agent-waiting-1"), (2, "agent-waiting-2"), (3, "agent-waiting-3"), (7, "agent-waiting-3")]
)
def test_the_automation_picks_a_gif_that_exists(waiting, gif):
    [template] = [step["data"]["gif"] for step in AUTOMATION["actions"] if "gif" in step.get("data", {})]
    assert render(template, states=lambda entity_id: str(waiting)) == gif
    assert (EXAMPLE / "gifs" / f"{gif}.gif").is_file()


def test_the_automation_uses_what_the_package_defines():
    text = (EXAMPLE / "automation.yaml").read_text()
    names = {s["name"] for s in (WAITING, SIGNATURE, *PACKAGE["template"][0]["sensor"])}
    sensors = {"sensor." + name.lower().replace(" ", "_") for name in names}
    assert set(re.findall(r"sensor\.agent_marquee_\w+", text)) <= sensors
    [play] = [step for step in AUTOMATION["actions"] if step.get("action", "").startswith("rest_command.")]
    assert play["action"].removeprefix("rest_command.") in PACKAGE["rest_command"]
    assert play["continue_on_error"] is True


def test_the_example_holds_placeholders_only():
    hosts = {re.sub(r"^https?://([^/:]+).*", r"\1", value) for key, value in SECRETS.items() if key.endswith("_url")}
    assert hosts == {"vigil.example.com", "192.0.2.10"}
    assert SECRETS["agent_marquee_access_client_secret"] == "REPLACE_ME"
