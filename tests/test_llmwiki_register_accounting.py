"""The register page's stated accounting matches its own counted ledger (#786).

``llmwiki/40-hardware/registers.md`` states its claim totals three times: the
"Audited result" banner, the "Auditable accounting" table, and implicitly the
``Claim count`` column of the counted ledger that its ``awk`` command sums.
Rows were added to the ledger without the banner following (it read 348 while
the command printed 456), so this test recomputes the ledger the way the
page's ``awk`` command does and fails when either stated copy drifts.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
import re

REGISTERS = Path(__file__).resolve().parents[1] / "llmwiki/40-hardware/registers.md"
PROVEN = ("firmware-proven", "hardware-toggle-proven")
COUNT = re.compile(r"^\s*[0-9]+\s*$")


def _text() -> str:
    return REGISTERS.read_text(encoding="utf-8")


def _ledger(text: str) -> Counter[str]:
    """Sum column 7 per grade (column 5), exactly as the page's awk command.

    ``awk -F'|'`` numbers fields from 1, and a row's leading ``|`` makes field
    1 empty, so awk ``$5``/``$7`` are ``split("|")[4]``/``[6]`` here. Rows count
    only between the ``counted-ledger`` markers, start with ``|`` and have a
    bare integer in column 7, which skips headers and separator rows.
    """
    totals: Counter[str] = Counter()
    on = False
    for line in text.splitlines():
        if "counted-ledger:start" in line:
            on = True
            continue
        if "counted-ledger:end" in line:
            on = False
            continue
        if not on or not line.startswith("|"):
            continue
        fields = line.split("|")
        if len(fields) < 8 or not COUNT.match(fields[6]):
            continue
        grade = re.sub(r"[`\s]", "", fields[4])
        totals[grade] += int(fields[6])
    return totals


def _banner(text: str) -> tuple[int, int, dict[str, int], int]:
    """Parse the Audited result banner: proven, total, per-grade terms, sum."""
    match = re.search(
        r"\*\*Audited result: (\d+) of (\d+) counted current register claims are "
        r"proven: (.*?) = (\d+); (.*?) = (\d+)\.\*\*",
        text,
    )
    assert match, "registers.md: Audited result banner not found or reworded"
    proven, total = int(match.group(1)), int(match.group(2))
    proven_terms = re.findall(r"(\d+) `([a-z-]+)`", match.group(3))
    assert int(match.group(4)) == proven
    assert {grade for _, grade in proven_terms} == set(PROVEN)
    terms = {grade: int(value) for value, grade in proven_terms}
    # The second clause repeats the proven grades as bare numbers, in order.
    second = match.group(5)
    named = {g: int(v) for v, g in re.findall(r"(\d+) `([a-z-]+)`", second)}
    bare = [int(v) for v in re.findall(r"(?:^|\+ )(\d+)(?= \+|$)", second)]
    for grade in PROVEN:
        assert bare and bare.pop(0) == terms[grade], second
    terms.update(named)
    return proven, total, terms, int(match.group(6))


def _accounting_table(text: str) -> tuple[dict[str, int], int, int, str]:
    section = text.split("## Auditable accounting", 1)[1].split("\n## ", 1)[0]
    rows = {
        grade: int(count)
        for grade, count in re.findall(
            r"^\| `([a-z-]+)` \| (\d+) \|", section, re.MULTILINE
        )
    }
    total = re.search(
        r"^\| \*\*Current total\*\* \| \*\*(\d+)\*\* \| \*\*(\d+) proven "
        r"\(([0-9.]+)%\)\*\* \|",
        section,
        re.MULTILINE,
    )
    assert total, "registers.md: Current total row not found or reworded"
    return rows, int(total.group(1)), int(total.group(2)), total.group(3)


def test_ledger_has_rows() -> None:
    """Guard the parser: an empty ledger would make every comparison vacuous."""
    ledger = _ledger(_text())
    assert sum(ledger.values()) > 0
    assert set(PROVEN) <= set(ledger)


def test_audited_result_banner_matches_ledger() -> None:
    text = _text()
    ledger = _ledger(text)
    total = sum(ledger.values())
    proven = sum(ledger[grade] for grade in PROVEN)
    stated_proven, stated_total, terms, stated_sum = _banner(text)
    assert (stated_proven, stated_total, stated_sum) == (proven, total, total)
    nonzero = {grade: count for grade, count in ledger.items() if count}
    assert terms == nonzero


def test_accounting_table_matches_ledger() -> None:
    text = _text()
    ledger = _ledger(text)
    rows, stated_total, stated_proven, percent = _accounting_table(text)
    total = sum(ledger.values())
    proven = sum(ledger[grade] for grade in PROVEN)
    for grade, count in rows.items():
        assert ledger.get(grade, 0) == count, grade
    assert set(ledger) <= set(rows), "a ledger grade is missing from the table"
    assert (stated_total, stated_proven) == (total, proven)
    assert percent == f"{proven / total * 100:.1f}"
