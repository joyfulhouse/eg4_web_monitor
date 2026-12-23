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
    if target == "minimum":
        assert ha_version == "2026.11.0"
    else:
        assert re.fullmatch(r"2026\.12\.\d+", ha_version)
    assert json.loads((ROOT / "hacs.json").read_text())["homeassistant"] == "2026.11.0"
    assert pins[1] == pins[0].replace("homeassistant==", "pytest-homeassistant==")
    assert len(pins) == 7
    assert re.fullmatch(r"aiousbwatcher==\S+", pins[2])
    assert re.fullmatch(r"serialx==\S+", pins[3])
    # Temporary habluetooth pin; see test_pin_matches_ha_constraints.
    assert re.fullmatch(r"habluetooth==\S+", pins[4])
    assert re.fullmatch(r"aiohasupervisor==\S+", pins[5])
    assert re.fullmatch(r"pymodbus==\S+", pins[6])


def test_requirements_leave_the_hassio_client_to_the_constraints() -> None:
    """Each HA release needs its own version, so the shared file must not pin one."""
    lines = (ROOT / "tests/requirements-test.txt").read_text().splitlines()
    assert "aiohasupervisor" in lines


def test_requirements_are_resolved_for_the_versions_under_test() -> None:
    """The dry run of the manifest's requirements covers the two tested releases."""
    workflow = yaml.safe_load(
        (ROOT / ".github/workflows/quality-validation.yml").read_text()
    )
    matrix = workflow["jobs"]["bronze-requirements-resolve"]["strategy"]["matrix"]
    pinned = [
        line.removeprefix("homeassistant==")
        for target in ("minimum", "latest")
        for line in (ROOT / f"tests/constraints-ha-{target}.txt")
        .read_text()
        .splitlines()
        if line.startswith("homeassistant==")
    ]
    assert [leg["ha"] for leg in matrix["include"]] == pinned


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

    names = ("aiousbwatcher==", "serialx==", "aiohasupervisor==")
    components = Path(homeassistant.__file__).parent / "components"
    usb_requirements = {
        requirement.split("==", maxsplit=1)[0]: requirement
        for component in ("usb", "hassio")
        for requirement in json.loads(
            (components / component / "manifest.json").read_text()
        )["requirements"]
        if requirement.startswith(names)
    }
    assert set(usb_requirements) == {"aiousbwatcher", "serialx", "aiohasupervisor"}
    constraint_usb_pins = {pin for pin in pins if pin.startswith(names)}
    assert constraint_usb_pins == set(usb_requirements.values())


@pytest.mark.parametrize("package", ["habluetooth", "pymodbus"])
@pytest.mark.parametrize("target", ["minimum", "latest"])
def test_pin_matches_ha_constraints(target: str, package: str) -> None:
    """These pins are the ones the pinned HA release requires.

    Home Assistant ships its own package_constraints.txt, so a pin can be checked
    against the installed release.

    - habluetooth (temporary): without the pin CI resolved 10.x, which breaks
      pytest-homeassistant's bluetooth fixtures on every hass-fixture test. Remove
      it here and in the constraints files once HA supports habluetooth 10.x.
    - pymodbus: without the pin a fresh install on 2026-12-23 got 3.17.0, which
      renamed ModbusPDU. HA's modbus integration imports that name.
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
        if line.startswith(f"{package}==")
    }
    assert len(required) == 1
    assert {pin for pin in pins if pin.startswith(f"{package}==")} == required
    assert version(package) == required.pop().removeprefix(f"{package}==")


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
