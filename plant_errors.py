"""
plant_errors.py - Stage 2: hide known mistakes in the reports, and keep the key.

For one batch (a seed and a difficulty level) this file:

  1. builds several clean company reports (make_reports.py);
  2. plants ERRORS in some of them, each a mistake real reports contain;
  3. plants innocent LOOK-ALIKES that seem wrong at first glance but are fine;
  4. shuffles the reports and numbers them R01, R02, ... so nobody can find
     the planted ones by position;
  5. writes the reports (what detectors read) and, separately, the answer key
     (only score.py reads it).

Errors:
  total_mismatch            a total that doesn't equal the sum of its lines
  net_income_mismatch       net income differs between the statements
  balance_sheet_imbalance   total assets != total liabilities + equity
  commentary_contradiction  commentary says the opposite of the tables
  wrong_percentage          a stated % change that doesn't match the numbers
  units_mixup               a figure in thousands where millions are used

Innocent look-alikes (NOT errors):
  rounding                  a total that is off by 0.1 because of rounding
  restatement               prior-year figures restated, explained in a note
  non_gaap                  a clearly labelled non-GAAP measure

Each error in the key lists the refs a detector may point at to get credit:
the lines changed, plus the totals and cross-checks that the change breaks.

Run it with:   python plant_errors.py --seed 1 --level easy
(writes data/easy/seed_001/reports/*.md and data/easy/seed_001/key/answer_key.json)
"""

import argparse
import copy
import json
import random
import sys
from pathlib import Path

import accounting
from make_reports import build_model, build_report, true_values, write_sentence
from report_format import YEARS, fmt_amount, fmt_pct, render

DATA_DIR = Path(__file__).parent / "data"

ERROR_TYPES = ["total_mismatch", "net_income_mismatch", "balance_sheet_imbalance",
               "commentary_contradiction", "wrong_percentage", "units_mixup"]
LOOKALIKE_KINDS = ["rounding", "restatement", "non_gaap"]

LEVELS = {
    # easy: big, obvious errors, one per report, fixed sentence templates
    "easy": dict(size=(0.06, 0.15), min_gap=5.0, pct_shift=(3.0, 8.0), units_in="table"),
    # hard: small errors (just above rounding), up to two per report, varied wording
    "hard": dict(size=(0.01, 0.03), min_gap=1.0, pct_shift=(0.8, 2.5), units_in="commentary"),
    # expert: errors only 0.3-0.9 off (just above the 0.2 rounding limit), % off by under a point,
    # two errors in most reports, rounding look-alikes right AT the 0.2 limit, every look-alike kind
    "expert": dict(size=(0.0002, 0.0007), min_gap=0.3, pct_shift=(0.3, 0.7), units_in="commentary",
                   rounding=0.2),
}


class PlantFailed(Exception):
    pass


# ---------------------------------------------------------------- small helpers

def table_rows(report):
    return {(sec, row["key"]): row for sec in ("HL", "IS", "BS", "CF") for row in report[sec]}


def growth_item(report, metric):
    return next(i for i in report["MC"] if i["kind"] == "growth" and i["metric"] == metric)


def gap_size(base, rng, cfg):
    """How far off a planted number is: a share of the line, never below the minimum."""
    return round(max(cfg["min_gap"], abs(base) * rng.uniform(*cfg["size"])), 1)


def current_violations(report):
    cells = accounting.cells_from_report(report)
    return {identity.name: (identity, g) for identity, g in accounting.violations(cells)}, cells


def current_gaps(report):
    cells = accounting.cells_from_report(report)
    out = {}
    for identity in accounting.build_identities(set(cells)):
        g = accounting.gap(identity, cells)
        out[identity.name] = (identity, round(g or 0.0, 4))
    return out, cells


# ---------------------------------------------------------------- the errors

def plant_total_mismatch(r, rng, cfg):
    rows = table_rows(r)
    options = [c for c in [("IS", "sm"), ("IS", "ga"), ("IS", "rd"), ("IS", "total_opex"),
                           ("BS", "tcl"), ("CF", "cff")] if c in rows]
    row, col = rows[rng.choice(options)], rng.randrange(2)
    old = row["values"][col]
    new = round(old + gap_size(old, rng, cfg) * rng.choice([1, -1]), 1)
    row["values"][col] = new
    return (f"{row['label']} ({YEARS[col]}) was changed from {fmt_amount(old)} to {fmt_amount(new)}, "
            f"so the total it belongs to no longer adds up."), [row["ref"]]


def plant_net_income_mismatch(r, rng, cfg):
    rows = table_rows(r)
    col = rng.randrange(2)
    cf_ni, other, is_ni = rows[("CF", "cf_net_income")], rows[("CF", "d_other")], rows[("IS", "net_income")]
    delta = gap_size(cf_ni["values"][col], rng, cfg) * rng.choice([1, -1])
    cf_ni["values"][col] = round(cf_ni["values"][col] + delta, 1)
    other["values"][col] = round(other["values"][col] - delta, 1)   # keeps operating cash flow adding up
    return (f"Net income on the cash flow statement ({YEARS[col]}) is {fmt_amount(cf_ni['values'][col])}, "
            f"but the income statement shows {fmt_amount(is_ni['values'][col])}. 'Other operating items' "
            f"was shifted by the same amount, so operating cash flow still adds up."), [cf_ni["ref"], other["ref"]]


def plant_balance_sheet_imbalance(r, rng, cfg):
    rows = table_rows(r)
    col = rng.randrange(2)
    chain = rng.choice([["share_capital", "total_equity", "total_le"], ["prepaid", "tca", "total_assets"]])
    first = rows[("BS", chain[0])]
    delta = gap_size(first["values"][col], rng, cfg) * rng.choice([1, -1])
    for key in chain:
        rows[("BS", key)]["values"][col] = round(rows[("BS", key)]["values"][col] + delta, 1)
    ta, tle = rows[("BS", "total_assets")]["values"][col], rows[("BS", "total_le")]["values"][col]
    return (f"{first['label']} ({YEARS[col]}) and the totals above it were moved by {delta:+.1f}, so total "
            f"assets ({fmt_amount(ta)}) no longer equal total liabilities and equity ({fmt_amount(tle)})."), \
        [rows[("BS", k)]["ref"] for k in chain]


def plant_commentary_contradiction(r, rng, cfg, hard):
    rows = table_rows(r)
    metric = rng.choice(["revenue", "operating_income", "net_income", "cfo"])
    item = growth_item(r, metric)
    actual = f"{'rose' if item['direction'] == 'up' else 'fell'} {item['pct']:.1f}%"
    item["direction"] = "down" if item["direction"] == "up" else "up"
    if not hard:   # easy: also make up a different percentage
        item["pct"] = round(item["pct"] + rng.uniform(3, 10), 1)
    item["text"] = write_sentence(item)
    source = {"cfo": ("CF", "cfo")}.get(metric, ("IS", metric))
    return (f"Commentary {item['ref']} says {metric.replace('_', ' ')} "
            f"{'rose' if item['direction'] == 'up' else 'fell'} {item['pct']:.1f}%, but in the tables it {actual}."), \
        [item["ref"], rows[("HL", metric)]["ref"], rows[source]["ref"]]


def plant_wrong_percentage(r, rng, cfg, hard):
    rows = table_rows(r)
    metric = rng.choice(["revenue", "operating_income", "net_income", "cfo"])
    hl, item = rows[("HL", metric)], growth_item(r, metric)
    true_pct = hl["change"]
    shift = rng.uniform(*cfg["pct_shift"])
    direction = rng.choice([1, -1]) if abs(true_pct) > shift + 0.5 else (1 if true_pct >= 0 else -1)
    wrong = round(true_pct + direction * shift, 1)       # same sign as the truth, wrong size
    if not hard or rng.random() < 0.5:
        hl["change"] = wrong
        where = f"Highlights row {hl['ref']} shows {fmt_pct(wrong)}"
    else:
        item["pct"] = abs(wrong)
        item["text"] = write_sentence(item)
        where = f"Commentary {item['ref']} gives {fmt_pct(wrong)}"
    return (f"{where} for {metric.replace('_', ' ')}, but the figures give {fmt_pct(true_pct)}."), \
        [hl["ref"], item["ref"]]


def plant_units_mixup(r, rng, cfg):
    rows = table_rows(r)
    if cfg["units_in"] == "table":
        options = [c for c in [("IS", "sm"), ("IS", "ga"), ("IS", "rd"), ("IS", "interest"), ("IS", "tax")]
                   if c in rows]
        row, col = rows[rng.choice(options)], rng.randrange(2)
        old = row["values"][col]
        row["values"][col] = float(round(old * 1000))
        row["styles"][col] = "thousands"
        return (f"{row['label']} ({YEARS[col]}) is shown in thousands ({fmt_amount(row['values'][col], 'thousands')}) "
                f"although the report is in millions; it should read {fmt_amount(old)}."), [row["ref"]]
    # hard: a sentence quotes a figure in the wrong unit
    item = rng.choice([i for i in r["MC"] if i["kind"] in ("growth", "cash", "dividends")])
    old = item["value"]
    item["value"] = round(old * 1000, 1)
    item["text"] = write_sentence(item)
    source = {"cash": ("BS", "cash"), "dividends": ("CF", "dividends"),
              "cfo": ("CF", "cfo")}.get(item["metric"], ("IS", item["metric"]))
    refs = [item["ref"], rows[source]["ref"]]
    if ("HL", item["metric"]) in rows:
        refs.append(rows[("HL", item["metric"])]["ref"])
    return (f"Commentary {item['ref']} quotes ${item['value']:,.1f} million, a thousands figure labelled as "
            f"millions; the tables show {fmt_amount(old)}."), refs


def plant_error(report, kind, rng, cfg, hard, used):
    """Plant one error of this kind. Returns its key entry, or raises PlantFailed."""
    table_kinds = {"total_mismatch", "net_income_mismatch", "balance_sheet_imbalance"}
    for _ in range(30):
        trial = copy.deepcopy(report)
        if kind == "total_mismatch":
            description, refs = plant_total_mismatch(trial, rng, cfg)
        elif kind == "net_income_mismatch":
            description, refs = plant_net_income_mismatch(trial, rng, cfg)
        elif kind == "balance_sheet_imbalance":
            description, refs = plant_balance_sheet_imbalance(trial, rng, cfg)
        elif kind == "commentary_contradiction":
            description, refs = plant_commentary_contradiction(trial, rng, cfg, hard)
        elif kind == "wrong_percentage":
            description, refs = plant_wrong_percentage(trial, rng, cfg, hard)
        else:
            description, refs = plant_units_mixup(trial, rng, cfg)

        before, _ = current_violations(report)
        after, cells = current_violations(trial)
        new = [identity for name, (identity, _) in after.items() if name not in before]
        if (kind in table_kinds or (kind == "units_mixup" and cfg["units_in"] == "table")) and not new:
            continue        # a table error must break at least one check, or it isn't an error
        accepted = set(refs)
        for identity in new:
            touched = accounting.refs_of(identity, cells)
            accepted.add(touched[0])                  # the line that no longer adds up
            if len(touched) <= 2:                     # a one-to-one cross-check: both sides
                accepted.update(touched)
        if accepted & used:
            continue        # keep different errors and look-alikes apart
        report.clear()
        report.update(trial)
        used |= accepted
        return {"type": kind, "refs": sorted(accepted), "description": description}
    raise PlantFailed(kind)


# ---------------------------------------------------------------- the look-alikes

def plant_rounding(report, rng, used, step=0.1):
    """Nudge one total by 0.1 (0.2 at expert level): within rounding, so NOT an error."""
    for _ in range(30):
        trial = copy.deepcopy(report)
        rows = table_rows(trial)
        candidates = [("IS", "total_opex"), ("BS", "tca"), ("BS", "tcl"), ("BS", "total_equity"),
                      ("BS", "total_liabilities"), ("CF", "cfo"), ("CF", "cff")]
        if step > 0.1:   # a 0.2 nudge to operating cash flow would also shift its stated % change
            candidates.remove(("CF", "cfo"))
        options = [c for c in candidates if c in rows]
        row, col = rows[rng.choice(options)], rng.randrange(2)
        old = row["values"][col]
        row["values"][col] = round(old + rng.choice([step, -step]), 1)
        before, _ = current_gaps(report)
        after, cells = current_gaps(trial)
        if current_violations(trial)[0].keys() != current_violations(report)[0].keys():
            continue        # must stay within the tolerance everywhere
        refs = {row["ref"]}
        for name, (identity, g) in after.items():
            if abs(g - before[name][1]) > 1e-6:
                refs.add(accounting.refs_of(identity, cells)[0])
        if refs & used:
            continue
        report.clear()
        report.update(trial)
        used |= refs
        return {"kind": "rounding", "refs": sorted(refs), "description": (
            f"{row['label']} ({YEARS[col]}) shows {fmt_amount(row['values'][col])} where the lines add to "
            f"{fmt_amount(old)}: a {step:.1f} rounding difference, which the notes allow.")}
    raise PlantFailed("rounding")


def feature_lookalikes(report):
    """Key entries for look-alikes that were written into the report by make_reports.py."""
    rows = table_rows(report)
    entries, reserved = [], set()
    for note in report["NT"]:
        if note["kind"] == "restatement":
            refs = [note["ref"], rows[("IS", "cogs")]["ref"], rows[("IS", "sm")]["ref"]]
            entries.append({"kind": "restatement", "refs": refs, "description": (
                f"{note['ref']} gives previously reported FY2024 figures that differ from the table; the table "
                f"is restated and the note explains why.")})
            reserved |= set(refs) | {rows[("IS", "gross_profit")]["ref"], rows[("IS", "total_opex")]["ref"]}
        if note["kind"] == "non_gaap":
            item = next(i for i in report["MC"] if i["kind"] == "non_gaap")
            refs = [item["ref"], note["ref"]]
            entries.append({"kind": "non_gaap", "refs": refs, "description": (
                f"{item['ref']} quotes adjusted operating income, which differs from operating income but is "
                f"labelled non-GAAP and reconciled in {note['ref']}.")})
            reserved |= set(refs) | {rows[("IS", "ga")]["ref"]}
    return entries, reserved


# ---------------------------------------------------------------- one batch

def plan_batch(rng, level, n):
    """Which report gets which errors and look-alikes."""
    types = ERROR_TYPES[:]
    rng.shuffle(types)
    if level == "easy":
        n_errors, per_report_max = max(1, round(n * 2 / 3)), 1
        n_lookalikes = max(1, n // 2)
        with_errors = rng.sample(range(n), n_errors)
    elif level == "hard":
        n_errors, per_report_max = n + n // 3, 2
        n_lookalikes = n
        with_errors = rng.sample(range(n), max(1, n - 1))   # one clean report (when n > 1)
    else:   # expert: two errors in most reports, and two look-alikes per report on average
        with_errors = rng.sample(range(n), max(1, n - 1))
        n_errors, per_report_max = max(1, min(2 * len(with_errors), n + n // 2)), 2
        n_lookalikes = 2 * n
    errors = {i: [] for i in range(n)}
    order = list(with_errors)                 # every chosen report gets one error first,
    for _ in range(per_report_max - 1):       # then some get a second one (hard, expert)
        extra = list(with_errors)
        rng.shuffle(extra)
        order += extra
    for k in range(min(n_errors, len(order))):
        errors[order[k]].append(types[k % len(types)])
    kinds = LOOKALIKE_KINDS[:]
    rng.shuffle(kinds)
    lookalikes = {i: set() for i in range(n)}
    for j in range(n_lookalikes):
        kind = kinds[j % len(kinds)]
        choices = [i for i in range(n) if kind not in lookalikes[i]]
        lookalikes[rng.choice(choices)].add(kind)
    return errors, lookalikes


def build_batch(seed, level, n_reports=6):
    """Make one batch. Returns {"reports": {id: text}, "key": {...}, "truth": {...}}."""
    cfg, hard = LEVELS[level], level != "easy"
    rng = random.Random(f"report-auditor-{level}-{seed}")
    error_plan, lookalike_plan = plan_batch(rng, level, n_reports)

    built = []
    for i in range(n_reports):
        model = build_model(rng)
        features = lookalike_plan[i] & {"restatement", "non_gaap"}
        report = build_report(model, rng, level, features)
        lookalikes, used = feature_lookalikes(report)
        errors = []
        for kind in error_plan[i]:
            try:
                errors.append(plant_error(report, kind, rng, cfg, hard, used))
            except PlantFailed:
                # Very rare: this company has no free spot for that error. Use another type.
                for other in ERROR_TYPES:
                    try:
                        errors.append(plant_error(report, other, rng, cfg, hard, used))
                        break
                    except PlantFailed:
                        continue
        if "rounding" in lookalike_plan[i]:
            lookalikes.append(plant_rounding(report, rng, used, cfg.get("rounding", 0.1)))
        built.append((report, errors, lookalikes, model))

    # Shuffle, then number: position says nothing about what was planted.
    rng.shuffle(built)
    reports, key, truth = {}, {"seed": seed, "level": level, "n_reports": n_reports, "reports": {}}, {}
    error_no = lookalike_no = 0
    for i, (report, errors, lookalikes, model) in enumerate(built, start=1):
        rid = f"R{i:02d}"
        report["report_id"] = rid
        reports[rid] = render(report)
        for e in sorted(errors, key=lambda e: e["refs"]):
            error_no += 1
            e["id"] = f"E{error_no:02d}"
        for la in sorted(lookalikes, key=lambda la: la["refs"]):
            lookalike_no += 1
            la["id"] = f"L{lookalike_no:02d}"
        key["reports"][rid] = {"company": report["company"],
                               "errors": sorted(errors, key=lambda e: e["id"]),
                               "lookalikes": sorted(lookalikes, key=lambda la: la["id"])}
        truth[rid] = true_values(model)
    return {"reports": reports, "key": key, "truth": truth}


def batch_dir(level, seed, root=DATA_DIR):
    return Path(root) / level / f"seed_{seed:03d}"


def write_batch(batch, out_dir):
    """Reports go in reports/; the answer key and true values go in key/."""
    out_dir = Path(out_dir)
    (out_dir / "reports").mkdir(parents=True, exist_ok=True)
    (out_dir / "key").mkdir(parents=True, exist_ok=True)
    for old in (out_dir / "reports").glob("*.md"):
        old.unlink()
    for rid, text in batch["reports"].items():
        (out_dir / "reports" / f"{rid}.md").write_text(text, encoding="utf-8")
    (out_dir / "key" / "answer_key.json").write_text(json.dumps(batch["key"], indent=2), encoding="utf-8")
    (out_dir / "key" / "true_values.json").write_text(json.dumps(batch["truth"], indent=2), encoding="utf-8")


def load_reports(out_dir):
    """What a detector may read: the report texts, and nothing from key/."""
    folder = Path(out_dir) / "reports"
    return {p.stem: p.read_text(encoding="utf-8") for p in sorted(folder.glob("R*.md"))}


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Build one batch of reports with planted errors.")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--level", choices=sorted(LEVELS), default="easy")
    parser.add_argument("--reports", type=int, default=6, help="reports in the batch")
    args = parser.parse_args()
    batch = build_batch(args.seed, args.level, args.reports)
    out = batch_dir(args.level, args.seed)
    write_batch(batch, out)
    errors = sum(len(r["errors"]) for r in batch["key"]["reports"].values())
    looks = sum(len(r["lookalikes"]) for r in batch["key"]["reports"].values())
    print(f"Wrote {len(batch['reports'])} reports to {out.relative_to(Path(__file__).parent)}/reports")
    print(f"Planted {errors} errors and {looks} innocent look-alikes; the answer key is in key/ "
          f"(detectors never read it).")


if __name__ == "__main__":
    main()
