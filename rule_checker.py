"""
rule_checker.py - Detector (a): the rule-based baseline. No AI.

It does what a careful analyst does with a spreadsheet:

  1. re-key every table from the report text (report_format.parse);
  2. test every accounting identity (accounting.py): totals, balance,
     cross-statement ties; a gap above 0.2 is an error;
  3. if dividing one line by 1,000 closes the gap, call it a units mix-up;
  4. recompute every % change in the highlights;
  5. read the commentary with keyword rules ("increased", "fell", ...) and
     check the direction, the % and the $ amounts against the tables.

Rules are exact on arithmetic but brittle on language: a sentence worded
in a way the keyword list doesn't cover is skipped. That trade-off is
exactly what the benchmark measures.

Run it with:   python rule_checker.py data/easy/seed_001
(writes findings_rules.json in that folder; free, no API)
"""

import json
import re
import sys
from pathlib import Path

import accounting
from report_format import parse

UP_WORDS = re.compile(r"\b(increased|rose|grew|up)\b")
DOWN_WORDS = re.compile(r"\b(decreased|fell|declined|down)\b")
AMOUNT = re.compile(r"\$([\d,]+(?:\.\d+)?) million")
PERCENT = re.compile(r"(\d+(?:\.\d+)?)%")
# (words in the sentence, the line they talk about), checked in this order
METRICS = [
    ("operating activities", ("CF", "cfo")),
    ("operating income", ("IS", "operating_income")),
    ("net income", ("IS", "net_income")),
    ("revenue", ("IS", "revenue")),
    ("dividend", ("CF", "dividends")),
    ("cash", ("BS", "cash")),
]
TOL = accounting.TOLERANCE + 1e-9          # + a hair, so 0.2 computed in floating point still counts as 0.2
PCT_TOL = accounting.PCT_TOLERANCE + 1e-9
GROWTH = {("CF", "cfo"), ("IS", "operating_income"), ("IS", "net_income"), ("IS", "revenue")}


def finding(refs, error_type, explanation, cited):
    return {"refs": refs, "error_type": error_type, "explanation": explanation,
            "values_cited": [{"ref": ref, "value": v} for ref, v in cited]}


def units_culprit(identity, cells):
    """The cell that, divided by 1,000, would make this identity hold; else None."""
    g = accounting.gap(identity, cells)
    candidates = [(1, identity.result, True)] + [(coef, cell, False) for coef, cell in identity.terms]
    for coef, cell, is_result in candidates:
        v = accounting.value(cells, cell)
        if v is None or abs(v) < 1000:
            continue
        change = v / 1000 - v
        new_gap = g + change if is_result else g - coef * change
        if abs(new_gap) <= TOL:
            return cell
    return None


def check_identities(cells):
    out, units_seen = [], set()
    for identity, g in accounting.violations(cells):
        refs = accounting.refs_of(identity, cells)
        cited = [(cells[(s, k)]["ref"], accounting.value(cells, (s, k, c))) for s, k, c in identity.cells()]
        culprit = units_culprit(identity, cells)
        if culprit:
            ref = cells[culprit[:2]]["ref"]
            if ref in units_seen:
                continue
            units_seen.add(ref)
            v = accounting.value(cells, culprit)
            out.append(finding([ref, refs[0]], "units_mixup",
                               f"{ref} shows {v:,.1f}, which looks like thousands in a report in millions: "
                               f"dividing it by 1,000 makes '{identity.name}' hold.", cited[:6]))
            continue
        out.append(finding(refs, identity.kind, f"'{identity.name}' fails by {g:+.1f}.", cited[:6]))
    return out


def check_highlights(cells):
    out = []
    for key, label, _ in accounting.HL_LINES:
        row = cells.get(("HL", key))
        if not row:
            continue
        computed = accounting.pct_change(*row["values"])
        if row["change"] is not None and computed is not None and \
                abs(row["change"] - computed) > PCT_TOL:
            out.append(finding([row["ref"]], "wrong_percentage",
                               f"{label} change is shown as {row['change']:+.1f}% but the figures give {computed:+.1f}%.",
                               [(row["ref"], row["change"]), (row["ref"], row["values"][0]), (row["ref"], row["values"][1])]))
    return out


def check_sentence(ref, sentence, cells):
    low = sentence.lower()
    if "adjusted" in low or "non-gaap" in low:
        return []          # non-GAAP measures are allowed to differ
    if "gross margin" in low:
        rev, gp = cells.get(("IS", "revenue")), cells.get(("IS", "gross_profit"))
        stated = [float(p) for p in PERCENT.findall(sentence)]
        if rev and gp and len(stated) == 2:
            actual = [gp["values"][c] / rev["values"][c] * 100 for c in (0, 1)]
            if any(abs(s - a) > PCT_TOL for s, a in zip(stated, actual)):
                return [finding([ref, gp["ref"]], "commentary_contradiction",
                                f"Gross margins stated {stated} but the tables give {[round(a, 1) for a in actual]}.",
                                [(ref, stated[0])])]
        return []
    metric = next((line for words, line in METRICS if words in low), None)
    if metric is None or metric not in cells:
        return []
    row = cells[metric]
    current, prior = row["values"]
    true_amounts = [abs(v) for v in (current, prior) if v is not None]
    out = []
    for text in AMOUNT.findall(sentence):
        amount = float(text.replace(",", ""))
        if any(abs(amount - t) <= TOL for t in true_amounts):
            continue
        if any(abs(amount / 1000 - t) <= TOL for t in true_amounts):
            out.append(finding([ref, row["ref"]], "units_mixup",
                               f"The sentence says ${amount:,.1f} million; the table shows {true_amounts[0]:,.1f}.",
                               [(ref, amount), (row["ref"], current)]))
        else:
            out.append(finding([ref, row["ref"]], "commentary_contradiction",
                               f"The sentence says ${amount:,.1f} million; the table shows {true_amounts[0]:,.1f}.",
                               [(ref, amount), (row["ref"], current)]))
    pct = PERCENT.search(sentence)
    if metric in GROWTH and pct:
        actual = accounting.pct_change(current, prior)
        stated = float(pct.group(1))
        direction = "up" if UP_WORDS.search(low) else "down" if DOWN_WORDS.search(low) else None
        if actual is None:
            return out
        if direction and abs(actual) > PCT_TOL and (direction == "up") != (actual >= 0):
            out.append(finding([ref, row["ref"]], "commentary_contradiction",
                               f"The sentence says it went {direction}, but the tables give {actual:+.1f}%.",
                               [(ref, stated), (row["ref"], current), (row["ref"], prior)]))
        elif abs(stated - abs(actual)) > PCT_TOL:
            out.append(finding([ref, row["ref"]], "wrong_percentage",
                               f"The sentence says {stated:.1f}%, but the tables give {actual:+.1f}%.",
                               [(ref, stated), (row["ref"], current), (row["ref"], prior)]))
    return out


def detect(report_text):
    """Check one report. Returns the same result shape as the Claude detectors."""
    parsed = parse(report_text)
    cells = accounting.cells_from_parsed(parsed)
    findings = check_identities(cells) + check_highlights(cells)
    for ref, sentence in parsed["sentences"].items():
        if ref.startswith("MC-"):
            findings += check_sentence(ref, sentence, cells)
    return {"findings": findings, "steps": [], "turns": 0, "cost_usd": 0.0,
            "tokens": {"input": 0, "output": 0, "cache_write": 0, "cache_read": 0}, "error": None}


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from plant_errors import load_reports
    if len(sys.argv) != 2:
        print("Usage: python rule_checker.py data/easy/seed_001")
        return
    folder = Path(sys.argv[1])
    results = {rid: detect(text) for rid, text in load_reports(folder).items()}
    (folder / "findings_rules.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    for rid, result in results.items():
        print(f"{rid}: {len(result['findings'])} finding(s)")
        for f in result["findings"]:
            print(f"   {f['error_type']:<26} {', '.join(f['refs'])}  {f['explanation']}")
    print(f"Saved to {folder / 'findings_rules.json'}. Score it: python score.py {folder} rules")


if __name__ == "__main__":
    main()
