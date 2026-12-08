"""The README and the case study: every relative link resolves, every decision cited exists, and every figure the
case study quotes is in the evidence it links to (no number typed by hand that the scripts didn't write)."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CASE_STUDY = ROOT / "docs" / "case-study.md"
DOCS = [ROOT / "README.md", CASE_STUDY]
LINK = re.compile(r"\]\(([^)\s]+)\)")
DECISION = re.compile(r"\bD(\d+)\b")
COUNT = re.compile(r"\b\d+/\d+\b")
USD = re.compile(r"\b\d+\.\d{4} USD\b")


def decision_count() -> int:
    return len(re.findall(r"^## D\d+ ", (ROOT / "docs" / "decisions.md").read_text(encoding="utf-8"), re.M))


def results_rows() -> list[tuple[str, list[Path]]]:
    """The Results table: each row's result cell and the evidence files it links to."""
    section = CASE_STUDY.read_text(encoding="utf-8").split("## Results\n", 1)[1].split("\n## ", 1)[0]
    rows = [line for line in section.splitlines() if line.startswith("| ") and not line.startswith("| What")]
    out = []
    for row in rows:
        _what, result, evidence = (cell.strip() for cell in row.strip("|").split(" | "))
        out.append((result, [CASE_STUDY.parent / target for target in LINK.findall(evidence)]))
    return out


@pytest.mark.parametrize("path", DOCS, ids=lambda p: p.name)
def test_every_relative_link_resolves(path):
    text = path.read_text(encoding="utf-8")
    links = [t for t in LINK.findall(text) if not t.startswith(("http://", "https://", "#"))]
    assert links
    assert [t for t in links if not (path.parent / t.split("#")[0]).exists()] == []


@pytest.mark.parametrize("path", DOCS, ids=lambda p: p.name)
def test_every_decision_cited_exists(path):
    cited = {int(n) for n in DECISION.findall(path.read_text(encoding="utf-8"))}
    assert cited
    assert max(cited) <= decision_count()


def test_the_readme_links_the_case_study():
    assert "(docs/case-study.md)" in (ROOT / "README.md").read_text(encoding="utf-8")


def test_every_result_count_is_in_its_evidence():
    rows = results_rows()
    assert len(rows) >= 8
    for result, files in rows:
        assert files, f"no evidence linked for: {result}"
        evidence = "\n".join(f.read_text(encoding="utf-8") for f in files)
        counts = COUNT.findall(result)
        assert counts, f"no n/n count in: {result}"
        assert [c for c in counts if c not in evidence] == [], result


def test_every_cost_quoted_is_in_a_cost_file():
    bills = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "docs" / "evidence").glob("m*-cost.txt"))
    quoted = USD.findall(CASE_STUDY.read_text(encoding="utf-8"))
    assert len(quoted) >= 3
    assert [q for q in quoted if q not in bills] == []


def test_the_admission_table_lists_every_rule():
    rules = sorted(p.name for p in (ROOT / "policy" / "gatekeeper" / "rules").iterdir() if p.is_dir())
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert [r for r in rules if f"| `platform-{r}` |" not in readme] == []
