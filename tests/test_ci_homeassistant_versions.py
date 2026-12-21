"""Keep CI's minimum and current HA environments explicit and blocking."""

from importlib.metadata import version
import json
from pathlib import Path
import re

import homeassistant
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("job_name", ["gold-test-coverage", "platinum-strict-typing"])
def test_ha_gates_cover_minimum_and_latest(job_name: str) -> None:
    workflow = yaml.safe_load(
        (ROOT / ".github/workflows/quality-validation.yml").read_text()
    )
    job = workflow["jobs"][job_name]
    assert not job.get("continue-on-error", False)
    assert job["strategy"]["fail-fast"] is False
    assert job["strategy"]["matrix"]["include"] == [
        {
            "ha": "minimum",
            "python": "3.14",
            "constraints": "tests/constraints-ha-minimum.txt",
        },
        {
            "ha": "latest",
            "python": "3.14",
            "constraints": "tests/constraints-ha-latest.txt",
        },
    ]
    steps = job["steps"]
    setup = next(
        step
        for step in steps
        if step.get("uses", "").startswith("actions/setup-python@")
    )
    assert setup["with"]["python-version"] == "${{ matrix.python }}"
    installs = "\n".join(step.get("run", "") for step in steps)
    assert "-c ${{ matrix.constraints }}" in installs


@pytest.mark.parametrize("target", ["minimum", "latest"])
def test_ha_constraints_pin_core_plugin_and_usb_dependencies(target: str) -> None:
    pins = (ROOT / f"tests/constraints-ha-{target}.txt").read_text().splitlines()
    pins = [line for line in pins if line and not line.startswith("#")]
    assert pins[0].startswith("homeassistant==")
    ha_version = pins[0].removeprefix("homeassistant==")
    assert re.fullmatch(r"2026\.11\.\d+", ha_version)
    if target == "minimum":
        assert ha_version == "2026.11.0"
    assert json.loads((ROOT / "hacs.json").read_text())["homeassistant"] == "2026.11.0"
    assert pins[1] == pins[0].replace("homeassistant==", "pytest-homeassistant==")
    assert len(pins) == 5
    assert re.fullmatch(r"aiousbwatcher==\S+", pins[2])
    assert re.fullmatch(r"serialx==\S+", pins[3])
    # Temporary habluetooth pin; see test_habluetooth_pin_matches_ha_constraints.
    assert re.fullmatch(r"habluetooth==\S+", pins[4])


def test_installed_homeassistant_matches_a_constraints_leg() -> None:
    installed_ha = version("homeassistant")
    constrained_versions = {
        line.removeprefix("homeassistant==")
        for target in ("minimum", "latest")
        for line in (ROOT / f"tests/constraints-ha-{target}.txt")
        .read_text()
        .splitlines()
        if line.startswith("homeassistant==")
    }
    assert installed_ha in constrained_versions, (
        f"Installed Home Assistant {installed_ha} is not in constrained versions "
        f"{sorted(constrained_versions)}. Install with "
        "-c tests/constraints-ha-latest.txt or "
        "-c tests/constraints-ha-minimum.txt."
    )


@pytest.mark.parametrize("target", ["minimum", "latest"])
def test_usb_constraints_match_installed_home_assistant(target: str) -> None:
    constraints = ROOT / f"tests/constraints-ha-{target}.txt"
    pins = constraints.read_text().splitlines()
    ha_pin = next(
        line.removeprefix("homeassistant==")
        for line in pins
        if line.startswith("homeassistant==")
    )
    installed_ha = version("homeassistant")
    if ha_pin != installed_ha:
        pytest.skip(f"{target} pins HA {ha_pin}; installed HA is {installed_ha}")

    usb_manifest = Path(homeassistant.__file__).parent / "components/usb/manifest.json"
    requirements = json.loads(usb_manifest.read_text())["requirements"]
    usb_requirements = {
        requirement.split("==", maxsplit=1)[0]: requirement
        for requirement in requirements
        if requirement.startswith(("aiousbwatcher==", "serialx=="))
    }
    assert set(usb_requirements) == {"aiousbwatcher", "serialx"}
    constraint_usb_pins = {
        pin for pin in pins if pin.startswith(("aiousbwatcher==", "serialx=="))
    }
    assert constraint_usb_pins == set(usb_requirements.values())


@pytest.mark.parametrize("target", ["minimum", "latest"])
def test_habluetooth_pin_matches_ha_constraints(target: str) -> None:
    """The temporary habluetooth pin is the one the pinned HA release requires.

    Without it CI resolved habluetooth 10.x, which breaks pytest-homeassistant's
    bluetooth fixtures on every hass-fixture test. Home Assistant ships its own
    package_constraints.txt, so the pin can be checked against the installed
    release. Remove the pin and this test once HA supports habluetooth 10.x.
    """
    pins = (ROOT / f"tests/constraints-ha-{target}.txt").read_text().splitlines()
    ha_pin = next(
        line.removeprefix("homeassistant==")
        for line in pins
        if line.startswith("homeassistant==")
    )
    installed_ha = version("homeassistant")
    if ha_pin != installed_ha:
        pytest.skip(f"{target} pins HA {ha_pin}; installed HA is {installed_ha}")
    ha_constraints = (
        Path(homeassistant.__file__).parent / "package_constraints.txt"
    ).read_text()
    required = {
        line.strip()
        for line in ha_constraints.splitlines()
        if line.startswith("habluetooth==")
    }
    assert len(required) == 1
    assert {pin for pin in pins if pin.startswith("habluetooth==")} == required
    assert version("habluetooth") == required.pop().removeprefix("habluetooth==")


def test_auxiliary_ha_jobs_use_latest_environment() -> None:
    workflow = yaml.safe_load(
        (ROOT / ".github/workflows/quality-validation.yml").read_text()
    )
    for name in ("platinum-comprehensive-tests", "platinum-validation-script"):
        steps = workflow["jobs"][name]["steps"]
        setup = next(
            step
            for step in steps
            if step.get("uses", "").startswith("actions/setup-python@")
        )
        assert setup["with"]["python-version"] == "3.14"
        assert any(
            "-c tests/constraints-ha-latest.txt" in step.get("run", "")
            for step in steps
        )


def test_mypy_uses_the_active_python_version() -> None:
    config = (ROOT / "tests/mypy.ini").read_text()
    assert not re.search(r"^python_version\s*=", config, flags=re.MULTILINE)
