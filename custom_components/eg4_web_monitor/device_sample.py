"""Prefilled link to the public "Device Sample" issue form of pylxpweb.

Nothing is sent from here: the owner opens the link, reads the answers and
submits the form on GitHub. The answers must never identify an installation.
"""

from __future__ import annotations

from collections.abc import Mapping
import re
from typing import Any
from urllib.parse import quote, urlencode

import pylxpweb

from .const import (
    CONF_CONNECTION_TYPE,
    CONF_PLANT_NAME,
    CONNECTION_TYPE_HTTP,
    CONNECTION_TYPE_HYBRID,
)
from .model_selection import Observation

FORM_URL = "https://github.com/joyfulhouse/pylxpweb/issues/new"
FORM_TEMPLATE = "device_sample.yml"
_MODEL_NAME = re.compile(r"[\w .,+/()-]{1,60}", re.ASCII)
# A serial number, IP address or coordinate has more digits than any model name.
_MAX_MODEL_DIGITS = 6
_HOST = re.compile(r"\d+\.\d+\.\d+|[a-z]{2,}\.[a-z]{2,}", re.IGNORECASE)


def _portal_model(entry_data: Mapping[str, Any], obs: Observation) -> str | None:
    """Return the portal's model name; a local entry only has a derived one.

    The name is text from outside, and the form is public. So a name that could
    hold a serial number, an address or the station's name is left out.
    """
    mode = entry_data.get(CONF_CONNECTION_TYPE, CONNECTION_TYPE_HTTP)
    name = obs.detected.strip()
    if (
        mode not in (CONNECTION_TYPE_HTTP, CONNECTION_TYPE_HYBRID)
        or name == "Unknown"
        or not _MODEL_NAME.fullmatch(name)
        or sum(char.isdigit() for char in name) > _MAX_MODEL_DIGITS
        or _HOST.search(name)
    ):
        return None
    station = _letters(entry_data.get(CONF_PLANT_NAME))
    return None if station and station in _letters(name) else name


def _letters(text: str | None) -> str:
    """Return only the letters and digits, in lower case."""
    return "".join(char for char in (text or "").casefold() if char.isalnum())


def sample_answers(
    entry_data: Mapping[str, Any],
    device: Mapping[str, Any],
    obs: Observation,
) -> dict[str, str]:
    """Return the form answers, keyed by the field ids of the issue form."""
    sample = []
    if obs.words:
        sample.append(f"HOLD_MODEL: 0x{obs.words[1]:04X}{obs.words[0]:04X}")
    if obs.rating is not None:
        sample.append(f"Power rating code: {obs.rating}")
    pv_inputs = (device.get("features") or {}).get("pv_string_count")
    if type(pv_inputs) is int:
        sample.append(f"PV inputs assumed by the integration: {pv_inputs}")
    mode = entry_data.get(CONF_CONNECTION_TYPE, CONNECTION_TYPE_HTTP)
    sample.append(f"Connection: {mode}")
    sample.append(f"pylxpweb: {pylxpweb.__version__}")

    answers = {"firmware": obs.firmware, "type_code": str(obs.h19)}
    if model := _portal_model(entry_data, obs):
        answers["portal_model"] = model
    answers["sample"] = "\n".join(sample)
    return answers


def sample_url(answers: Mapping[str, str]) -> str:
    """Return the link that opens the form with these answers filled in."""
    title = f"Device sample: type code {answers['type_code']}, {answers['firmware']}"
    return f"{FORM_URL}?" + urlencode(
        {"template": FORM_TEMPLATE, "title": title, **answers}, quote_via=quote
    )


def sample_preview(answers: Mapping[str, str]) -> str:
    """Return the same answers as a code block for the options dialog."""
    lines = [f"Firmware: {answers['firmware']}", f"Type code: {answers['type_code']}"]
    if model := answers.get("portal_model"):
        lines.append(f"Portal model: {model}")
    return "\n".join(["```", *lines, answers["sample"], "```"])
