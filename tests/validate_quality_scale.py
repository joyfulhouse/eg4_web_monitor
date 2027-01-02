#!/usr/bin/env python3
"""Validate quality_scale.yaml against Home Assistant Core's 54-rule schema.

Mirrors ``script/hassfest/quality_scale.py`` from ``home-assistant/core``
(20 Bronze + 10 Silver + 21 Gold + 3 Platinum rules) so custom integrations
are held to the exact same Integration Quality Scale contract as Core.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

# Exact rule registry from home-assistant/core script/hassfest/quality_scale.py
TIER_RULES: dict[str, tuple[str, ...]] = {
    "bronze": (
        "action-setup",
        "appropriate-polling",
        "brands",
        "common-modules",
        "config-flow",
        "config-flow-test-coverage",
        "dependency-transparency",
        "docs-actions",
        "docs-conditions",
        "docs-high-level-description",
        "docs-installation-instructions",
        "docs-removal-instructions",
        "docs-triggers",
        "entity-event-setup",
        "entity-unique-id",
        "has-entity-name",
        "runtime-data",
        "test-before-configure",
        "test-before-setup",
        "unique-config-entry",
    ),
    "silver": (
        "action-exceptions",
        "config-entry-unloading",
        "docs-configuration-parameters",
        "docs-installation-parameters",
        "entity-unavailable",
        "integration-owner",
        "log-when-unavailable",
        "parallel-updates",
        "reauthentication-flow",
        "test-coverage",
    ),
    "gold": (
        "devices",
        "diagnostics",
        "discovery",
        "discovery-update-info",
        "docs-data-update",
        "docs-examples",
        "docs-known-limitations",
        "docs-supported-devices",
        "docs-supported-functions",
        "docs-troubleshooting",
        "docs-use-cases",
        "dynamic-devices",
        "entity-category",
        "entity-device-class",
        "entity-disabled-by-default",
        "entity-translations",
        "exception-translations",
        "icon-translations",
        "reconfiguration-flow",
        "repair-issues",
        "stale-devices",
    ),
    "platinum": (
        "async-dependency",
        "inject-websession",
        "strict-typing",
    ),
}

TIER_ORDER = ("bronze", "silver", "gold", "platinum")
ALL_RULES = {rule for rules in TIER_RULES.values() for rule in rules}

# Exact regex from home-assistant/core script/hassfest/quality_scale.py
PULL_REQUEST_REFERENCE = re.compile(
    r"github\.com/[\w.-]+/[\w.-]+/pull/\d+"
    r"|[\w.-]+/[\w.-]+#\d+"
    r"|\bPR\s*#?\d+"
    r"|(?<![\w&/])#\d{3,}\b",
    re.IGNORECASE,
)


def validate_quality_scale(integration_dir: Path) -> list[str]:
    """Validate ``quality_scale.yaml`` and ``manifest.json`` consistency."""
    errors: list[str] = []
    manifest_path = integration_dir / "manifest.json"
    iqs_path = integration_dir / "quality_scale.yaml"

    if not manifest_path.is_file():
        return [f"Missing {manifest_path}"]
    if not iqs_path.is_file():
        return [f"Missing {iqs_path}"]

    manifest: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    declared_tier = manifest.get("quality_scale")
    if declared_tier not in TIER_ORDER:
        errors.append(
            f"manifest.json quality_scale must be one of {TIER_ORDER}, got {declared_tier!r}"
        )
        return errors

    data = yaml.safe_load(iqs_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("rules"), dict):
        return ["quality_scale.yaml must be a mapping with a top-level 'rules' dict"]

    rules: dict[str, Any] = data["rules"]
    unknown = sorted(set(rules) - ALL_RULES)
    missing_all = sorted(ALL_RULES - set(rules))
    if unknown:
        errors.append(f"Unknown quality_scale.yaml rules: {', '.join(unknown)}")
    if missing_all:
        errors.append(f"Missing quality_scale.yaml rules: {', '.join(missing_all)}")

    rules_met: set[str] = set()
    for rule_name, value in rules.items():
        if isinstance(value, str):
            if value not in ("todo", "done"):
                errors.append(
                    f"[{rule_name}] Shorthand value must be 'todo' or 'done' "
                    f"(exempt requires a dict with 'status: exempt' and 'comment'), got {value!r}"
                )
                continue
            status = value
            comment = None
        elif isinstance(value, dict):
            status = value.get("status")
            comment = value.get("comment")
            if status not in ("todo", "done", "exempt"):
                errors.append(f"[{rule_name}] Invalid status {status!r}")
                continue
            if not isinstance(comment, str) or not comment.strip():
                errors.append(
                    f"[{rule_name}] Dict entry requires a non-empty string 'comment'"
                )
            elif match := PULL_REQUEST_REFERENCE.search(comment):
                errors.append(
                    f"[{rule_name}] Comment must not reference a PR/issue ({match.group(0)})"
                )
        else:
            errors.append(
                f"[{rule_name}] Invalid rule value type {type(value).__name__}"
            )
            continue

        if status in ("done", "exempt"):
            rules_met.add(rule_name)

    # Every rule up through declared_tier must be met (done or exempt)
    declared_idx = TIER_ORDER.index(declared_tier)
    for tier in TIER_ORDER[: declared_idx + 1]:
        unmet = sorted(set(TIER_RULES[tier]) - rules_met)
        if unmet:
            errors.append(
                f"Declared tier '{declared_tier}' requires all {tier} rules to be "
                f"done/exempt; unmet: {', '.join(unmet)}"
            )

    return errors


def main() -> int:
    """CLI entrypoint."""
    integration_dir = Path("custom_components/eg4_web_monitor")
    errors = validate_quality_scale(integration_dir)
    if errors:
        print("❌ Home Assistant Quality Scale (quality_scale.yaml) validation failed:")
        for err in errors:
            print(f"  - {err}")
        return 1

    print(
        f"✅ quality_scale.yaml validated against all {len(ALL_RULES)} Home Assistant "
        "Core Integration Quality Scale rules (20 Bronze, 10 Silver, 21 Gold, 3 Platinum)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
