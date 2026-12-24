"""The register page's stated accounting matches its own counted ledger (#786).

``llmwiki/40-hardware/registers.md`` states its claim totals twice: the
"Audited result" banner and the "Auditable accounting" table. Both must equal
the sum of the ``Claim count`` column of the counted ledger, which the page's
``awk`` command prints. Rows were added to the ledger without the banner
following (it read 348 while the command printed 456), so this test recomputes
the ledger the way the ``awk`` command does and fails when either stated copy
drifts. The mutation tests at the end apply edits that slipped past an earlier
version of these checks, so each check is shown to fail when it should.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
import re

import pytest

REGISTERS = Path(__file__).resolve().parents[1] / "llmwiki/40-hardware/registers.md"
PROVEN = ("firmware-proven", "hardware-toggle-proven")
START_MARKER = "<!-- counted-ledger:start -->"
END_MARKER = "<!-- counted-ledger:end -->"
# re.ASCII: awk's [[:space:]] does not match Unicode spaces such as U+00A0,
# while Python's default \s does, which would let the two counts diverge.
COUNT = re.compile(r"^\s*[0-9]+\s*$", re.ASCII)
GRADE_NOISE = re.compile(r"[`\s]", re.ASCII)
BANNER = re.compile(
    r"\*\*Audited result: (\d+) of (\d+) counted current register claims are "
    r"proven: (.*?) = (\d+); (.*?) = (\d+)\.\*\*"
)
TERM = re.compile(r"(\d+)(?: `([a-z-]+)`)?")
TABLE_ROW = re.compile(r"\| `([a-z-]+)` \| (\d+) \| [^|]+ \|")
TOTAL_ROW = re.compile(
    r"\| \*\*Current total\*\* \| \*\*(\d+)\*\* \| \*\*(\d+) proven "
    r"\(([0-9.]+)%\)\*\* \|"
)


def _text() -> str:
    return REGISTERS.read_text(encoding="utf-8")


def _ledger(text: str) -> Counter[str]:
    """Sum column 7 per grade (column 5), exactly as the page's awk command.

    ``awk -F'|'`` numbers fields from 1, and a row's leading ``|`` makes field
    1 empty, so awk ``$5``/``$7`` are ``split("|")[4]``/``[6]`` here; a row
    needs 7 fields, not 8, because awk does not need a closing ``|``. Like
    awk, a line containing a marker string only toggles counting and is not
    itself counted, and the start test runs first.
    """
    totals: Counter[str] = Counter()
    on = False
    # awk splits records on "\n" only; str.splitlines() also splits on
    # characters such as U+2028, so it could count a row awk does not see.
    for line in text.split("\n"):
        if "counted-ledger:start" in line:
            on = True
            continue
        if "counted-ledger:end" in line:
            on = False
            continue
        if not on or not line.startswith("|"):
            continue
        fields = line.split("|")
        if len(fields) < 7 or not COUNT.match(fields[6]):
            continue
        grade = GRADE_NOISE.sub("", fields[4])
        totals[grade] += int(fields[6])
    return totals


def _marker_problems(text: str) -> list[str]:
    """The ledger is bounded by exactly one ordered pair of standalone markers.

    Checked apart from the awk emulation: the page's own awk example line
    contains both marker strings, so removing the real markers would not
    change what awk (or ``_ledger``) counts.
    """
    lines = [line.strip() for line in text.splitlines()]
    starts = [i for i, line in enumerate(lines) if line == START_MARKER]
    ends = [i for i, line in enumerate(lines) if line == END_MARKER]
    if len(starts) != 1 or len(ends) != 1:
        return [f"expected one {START_MARKER} and one {END_MARKER} line"]
    if starts[0] > ends[0]:
        return ["the ledger end marker precedes its start marker"]
    return []


def _terms(clause: str) -> list[tuple[int, str | None]]:
    """Split ``"33 + 12 + 277 `portal-correlated`"`` into (value, grade) terms."""
    terms: list[tuple[int, str | None]] = []
    for raw in clause.split(" + "):
        match = TERM.fullmatch(raw.strip())
        assert match, f"registers.md banner: unparsed term {raw!r}"
        terms.append((int(match.group(1)), match.group(2)))
    return terms


def _banner_problems(text: str, ledger: Counter[str]) -> list[str]:
    match = BANNER.search(text)
    if not match:
        return ["Audited result banner not found or reworded"]
    problems: list[str] = []
    total = sum(ledger.values())
    proven = sum(ledger[grade] for grade in PROVEN)
    if (int(match.group(1)), int(match.group(2))) != (proven, total):
        problems.append(f"banner says {match.group(1)} of {match.group(2)}")

    # First clause: each proven grade once, named, summing to the stated value.
    first = _terms(match.group(3))
    if [grade for _, grade in first] != list(PROVEN):
        problems.append(f"proven clause names {[g for _, g in first]}")
    if {g: v for v, g in first} != {g: ledger[g] for g in PROVEN}:
        problems.append("proven clause terms differ from the ledger")
    if sum(v for v, _ in first) != int(match.group(4)) or int(match.group(4)) != (
        proven
    ):
        problems.append("proven clause does not sum to the proven total")

    # Second clause: the proven values again as two bare terms, in order, then
    # every other nonzero grade exactly once, summing to the stated total.
    second = _terms(match.group(5))
    bare = [v for v, g in second if g is None]
    named = [(g, v) for v, g in second if g is not None]
    if bare != [ledger[g] for g in PROVEN] or [g for _, g in second[:2]] != [
        None,
        None,
    ]:
        problems.append(f"total clause must open with exactly {list(PROVEN)}")
    grades = [g for g, _ in named]
    if len(grades) != len(set(grades)):
        problems.append(f"total clause repeats a grade: {grades}")
    others = {g: c for g, c in ledger.items() if c and g not in PROVEN}
    if dict(named) != others:
        problems.append(f"total clause terms {dict(named)} != ledger {others}")
    if sum(v for v, _ in second) != int(match.group(6)) or int(match.group(6)) != total:
        problems.append("total clause does not sum to the ledger total")
    return problems


def _table_problems(text: str, ledger: Counter[str]) -> list[str]:
    if "## Auditable accounting" not in text:
        return ["Auditable accounting section not found"]
    section = text.split("## Auditable accounting", 1)[1].split("\n## ", 1)[0]
    # Markdown allows indented table rows; recognise them so none is skipped.
    table = [
        line.strip() for line in section.splitlines() if line.lstrip().startswith("|")
    ]
    if len(table) < 3:
        return ["accounting table not found"]
    problems: list[str] = []
    rows: dict[str, int] = {}
    totals = []
    # table[0] is the header row and table[1] its separator.
    for line in table[2:]:
        if row := TABLE_ROW.fullmatch(line):
            if row.group(1) in rows:
                problems.append(f"table repeats grade {row.group(1)}")
            rows[row.group(1)] = int(row.group(2))
        elif total_row := TOTAL_ROW.fullmatch(line):
            totals.append(total_row)
        else:
            problems.append(f"unparsed accounting row: {line}")
    if len(totals) != 1:
        return [*problems, "expected exactly one Current total row"]
    for grade, count in rows.items():
        if ledger.get(grade, 0) != count:
            problems.append(f"table {grade} {count} != ledger {ledger.get(grade, 0)}")
    missing = set(ledger) - set(rows)
    if missing:
        problems.append(f"ledger grades missing from the table: {sorted(missing)}")
    total = sum(ledger.values())
    proven = sum(ledger[grade] for grade in PROVEN)
    stated_total, stated_proven, percent = totals[0].groups()
    if (int(stated_total), int(stated_proven)) != (total, proven):
        problems.append(f"Current total says {stated_total}, {stated_proven} proven")
    if total and percent != f"{proven / total * 100:.1f}":
        problems.append(f"Current total percentage {percent}%")
    return problems


def _problems(text: str) -> list[str]:
    ledger = _ledger(text)
    if sum(ledger.values()) <= 0 or not set(PROVEN) <= set(ledger):
        return ["counted ledger is empty or lacks the proven grades"]
    return [
        *_marker_problems(text),
        *_banner_problems(text, ledger),
        *_table_problems(text, ledger),
    ]


def test_register_accounting_matches_ledger() -> None:
    assert _problems(_text()) == []


def _replace_once(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, old
    return text.replace(old, new)


def _row_without_final_pipe(text: str) -> str:
    return _replace_once(
        text,
        END_MARKER,
        f"| H999 | example | x | `inferred` | current | 1\n{END_MARKER}",
    )


def _extra_bare_term(text: str) -> str:
    total = sum(_ledger(text).values())
    return _replace_once(text, f" = {total}.**", f" + 1 = {total}.**")


def _duplicate_named_term(text: str) -> str:
    match = BANNER.search(text)
    assert match
    value, grade = next(
        (v, g) for v, g in reversed(_terms(match.group(5))) if g is not None
    )
    old = f"+ {value} `{grade}`"
    return _replace_once(text, old, f"+ 1 `{grade}` {old}")


def _unicode_space_after_a_count(text: str) -> str:
    """awk (C or C.UTF-8) stops counting a row whose count has a U+00A0."""
    return _replace_once(
        text,
        "| `lineage-inferred` | current | 1 | [`DATA_MAPPING.md` §2]",
        "| `lineage-inferred` | current | 1\u00a0| [`DATA_MAPPING.md` §2]",
    )


def _indented_table_row(text: str) -> str:
    firmware = _ledger(text)["firmware-proven"]
    row = f"| `firmware-proven` | {firmware} | yes |"
    return _replace_once(text, row, f"{row}\n | `firmware-proven` | 37 | yes |")


def _markers_removed(text: str) -> str:
    return _replace_once(_replace_once(text, START_MARKER, ""), END_MARKER, "")


def _unparsed_table_row(text: str) -> str:
    return _replace_once(
        text,
        "| `app-write-path-proven` | 0 | no |",
        "| app-write-path-proven | 7 | no |",
    )


@pytest.mark.parametrize(
    "mutate",
    [
        _row_without_final_pipe,
        _extra_bare_term,
        _duplicate_named_term,
        _markers_removed,
        _unparsed_table_row,
        _unicode_space_after_a_count,
        _indented_table_row,
    ],
    ids=lambda mutate: mutate.__name__.lstrip("_"),
)
def test_each_check_fails_on_a_drifted_page(mutate) -> None:
    """Each edit that once passed unnoticed now produces a problem."""
    assert _problems(mutate(_text()))


def test_row_without_final_pipe_counts_like_awk() -> None:
    """awk counts a ledger row with no closing pipe, so the emulation does too."""
    text = _text()
    assert _ledger(_row_without_final_pipe(text))["inferred"] == (
        _ledger(text)["inferred"] + 1
    )
