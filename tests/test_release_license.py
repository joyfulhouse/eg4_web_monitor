"""The HACS archive includes only the component directory."""

from pathlib import Path


def test_component_bundles_repository_license() -> None:
    root = Path(__file__).resolve().parents[1]
    notice = root / "custom_components" / "eg4_web_monitor" / "LICENSE"
    assert notice.is_file() and not notice.is_symlink()
    assert notice.read_bytes() == (root / "LICENSE").read_bytes()
