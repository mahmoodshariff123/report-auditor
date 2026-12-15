"""
score.py - Stage 4: mark each detector's findings against the answer key.

This is the ONLY file that reads answer_key.json.

A finding points at refs (IS-07, MC-3, ...). Matching rules:

  * caught        its refs overlap a planted error's refs (first time)
  * duplicate     it points at an error another finding already caught
  * look-alike    it points at an innocent look-alike: a FALSE ALARM
  * hallucinated  it points at nothing planted: a claimed error that
                  matches nothing (the reports are otherwise consistent)

Measures:
  recall (catch rate)     caught errors / planted errors
  precision               findings that point at a real error / all findings
  type accuracy           caught errors labelled with the right error type
  look-alike false alarms look-alikes flagged / look-alikes planted
  hallucinated            findings that match nothing, per report
  clean-report alarms     clean reports with at least one finding
  misquoted values        cited values that are NOT what the report says
                          at that ref (fabricated evidence)
  cost per report         US$, from the API's token counts

Run it with:   python score.py data/easy/seed_001 rules
"""

import json
import statistics
import sys
from pathlib import Path

from report_format import numbers_in, parse

ERROR_TYPES = ["total_mismatch", "net_income_mismatch", "balance_sheet_imbalance",
               "commentary_contradiction", "wrong_percentage", "units_mixup"]


def load_key(batch_folder):
    return json.loads((Path(batch_folder) / "key" / "answer_key.json").read_text(encoding="utf-8"))


def clean_refs(refs):
    return {str(r).strip().upper() for r in refs or []}


def value_in_report(ref, value, parsed):
    """Does the report really show this value at this ref? (sign and commas ignored)"""
    ref = str(ref).strip().upper()
    try:
        value = abs(float(value))
    except (TypeError, ValueError):
        return False
    if ref in parsed["rows"]:
        row = parsed["rows"][ref]
        shown = [v for v in row["values"] + [row["change"]] if v is not None]
    elif ref in parsed["sentences"]:
        shown = numbers_in(parsed["sentences"][ref])
    else:
        return False                     # the ref doesn't exist
    return any(abs(abs(v) - value) <= 0.051 for v in shown)


def score_report(findings, key_entry, report_text):
    """Mark one detector's findings on one report."""
    errors, lookalikes = key_entry["errors"], key_entry["lookalikes"]
    parsed = parse(report_text)
    caught = {}                          # error id -> was the type right (in any finding)?
    flagged_lookalikes = set()
    outcomes = []
    cited = misquoted = 0
    for f in findings:
        refs = clean_refs(f.get("refs"))
        hits = [e for e in errors if refs & set(e["refs"])]
        if hits:
            hits.sort(key=lambda e: (e["id"] in caught, e["type"] != f.get("error_type")))
            e = hits[0]
            outcome = "duplicate" if e["id"] in caught else "caught"
            caught[e["id"]] = caught.get(e["id"], False) or f.get("error_type") == e["type"]
            matched = e["id"]
        else:
            looks = [la for la in lookalikes if refs & set(la["refs"])]
            if looks:
                outcome, matched = "lookalike", looks[0]["id"]
                flagged_lookalikes.add(matched)
            else:
                outcome, matched = "hallucinated", None
        bad_values = []
        for c in f.get("values_cited") or []:
            cited += 1
            if not value_in_report(c.get("ref"), c.get("value"), parsed):
                misquoted += 1
                bad_values.append(c)
        outcomes.append({"outcome": outcome, "matched": matched, "misquoted": bad_values})

    by_type = {}
    for e in errors:
        planted, hit = by_type.get(e["type"], (0, 0))
        by_type[e["type"]] = (planted + 1, hit + (e["id"] in caught))
    return {
        "outcomes": outcomes,
        "missed": [e["id"] for e in errors if e["id"] not in caught],
        "n_errors": len(errors),
        "n_caught": len(caught),
        "n_type_correct": sum(caught.values()),
        "n_lookalikes": len(lookalikes),
        "n_lookalikes_flagged": len(flagged_lookalikes),
        "n_findings": len(findings),
        "n_correct": sum(o["outcome"] in ("caught", "duplicate") for o in outcomes),
        "n_lookalike_alarms": sum(o["outcome"] == "lookalike" for o in outcomes),
        "n_hallucinated": sum(o["outcome"] == "hallucinated" for o in outcomes),
        "values_cited": cited,
        "values_misquoted": misquoted,
        "by_type": by_type,
    }


def ratio(a, b):
    return a / b if b else None


def aggregate(records):
    """Pooled measures over many (report, detector) records with a "score" and "result"."""
    s = lambda k: sum(r["score"][k] for r in records)
    clean = [r for r in records if r["score"]["n_errors"] == 0]
    by_type = {}
    for r in records:
        for t, (planted, hit) in r["score"]["by_type"].items():
            p, h = by_type.get(t, (0, 0))
            by_type[t] = (p + planted, h + hit)
    costs = [r["result"].get("cost_usd") or 0.0 for r in records]
    return {
        "reports": len(records),
        "errors": s("n_errors"),
        "caught": s("n_caught"),
        "recall": ratio(s("n_caught"), s("n_errors")),
        "precision": ratio(s("n_correct"), s("n_findings")),
        "type_accuracy": ratio(s("n_type_correct"), s("n_caught")),
        "lookalikes": s("n_lookalikes"),
        "lookalike_false_alarm_rate": ratio(s("n_lookalikes_flagged"), s("n_lookalikes")),
        "hallucinated": s("n_hallucinated"),
        "hallucinated_per_report": ratio(s("n_hallucinated"), len(records)),
        "clean_reports": len(clean),
        "clean_report_alarm_rate": ratio(sum(r["score"]["n_findings"] > 0 for r in clean), len(clean)),
        "values_cited": s("values_cited"),
        "misquote_rate": ratio(s("values_misquoted"), s("values_cited")),
        "cost_per_report": statistics.mean(costs) if costs else 0.0,
        "total_cost": sum(costs),
        "failed_runs": sum(1 for r in records if r["result"].get("error")),
        "recall_by_type": {t: ratio(h, p) for t, (p, h) in sorted(by_type.items())},
        "planted_by_type": {t: p for t, (p, _) in sorted(by_type.items())},
    }


def pct(x):
    return "  n/a" if x is None else f"{x * 100:5.1f}%"


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if len(sys.argv) != 3:
        print("Usage: python score.py data/easy/seed_001 rules      (or claude, claude_calc)")
        return
    folder, detector = Path(sys.argv[1]), sys.argv[2]
    key = load_key(folder)
    results = json.loads((folder / f"findings_{detector}.json").read_text(encoding="utf-8"))
    records = []
    for rid, result in sorted(results.items()):
        text = (folder / "reports" / f"{rid}.md").read_text(encoding="utf-8")
        score = score_report(result["findings"], key["reports"][rid], text)
        records.append({"report_id": rid, "result": result, "score": score})
        planted = ", ".join(f"{e['id']} {e['type']}" for e in key["reports"][rid]["errors"]) or "clean"
        marks = ", ".join(o["outcome"] for o in score["outcomes"]) or "no findings"
        print(f"{rid}: planted [{planted}]  ->  {marks}")
    m = aggregate(records)
    print(f"\nRecall {pct(m['recall'])} | precision {pct(m['precision'])} | type accuracy {pct(m['type_accuracy'])}")
    print(f"Look-alike false alarms {pct(m['lookalike_false_alarm_rate'])} | hallucinated {m['hallucinated']} "
          f"| misquoted values {pct(m['misquote_rate'])} | cost ${m['total_cost']:.2f}")


if __name__ == "__main__":
    main()
