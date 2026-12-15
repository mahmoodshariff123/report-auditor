"""
make_reports.py - Stage 1: invent companies and write their annual reports.

Each company is ONE consistent financial model. Every number in its report is
computed from that model, so the true value of every line is known:

    revenue, margins, working capital, capex, debt   (drawn at random)
        -> income statement  (profit)
        -> cash flow statement  (profit turned into cash)
        -> balance sheet  (what is owned and owed at year end)
        -> highlights, management commentary and notes (written from the numbers)

Money is kept in whole tenths of a million internally, so totals add up
exactly. The report shows two years (FY2025 and FY2024); FY2023 is only used
as the opening balance sheet.

The reports are clean. plant_errors.py adds the mistakes and look-alikes.

Run it with:   python make_reports.py --seed 7 --level hard
(prints one clean sample report)
"""

import argparse
import random
import sys

from accounting import BS_LINES, CF_LINES, HL_LINES, IS_LINES
from report_format import money, render

# ---------------------------------------------------------------- the companies

SECTORS = {
    "Industrial components": dict(
        names=["Components", "Engineering", "Industries"], gm=(0.28, 0.36), sm=(0.05, 0.08),
        ga=(0.06, 0.09), rd=(0.02, 0.04), inventory_days=(60, 95), ar_days=(45, 70), ap_days=(40, 60),
        ppe_ratio=(0.35, 0.55), capex=(0.04, 0.07), da_rate=(0.10, 0.14),
        capex_note="new machining lines and factory upgrades"),
    "Software": dict(
        names=["Software", "Systems", "Analytics"], gm=(0.68, 0.80), sm=(0.20, 0.27),
        ga=(0.08, 0.11), rd=(0.14, 0.20), inventory_days=None, ar_days=(50, 75), ap_days=(20, 35),
        ppe_ratio=(0.08, 0.15), capex=(0.02, 0.04), da_rate=(0.18, 0.25),
        capex_note="data-centre equipment and office fit-outs"),
    "Food retail": dict(
        names=["Foods", "Markets", "Grocers"], gm=(0.24, 0.29), sm=(0.07, 0.09),
        ga=(0.07, 0.09), rd=None, inventory_days=(25, 40), ar_days=(3, 10), ap_days=(30, 45),
        ppe_ratio=(0.35, 0.50), capex=(0.03, 0.05), da_rate=(0.08, 0.11),
        capex_note="store refurbishments and refrigeration"),
    "Logistics": dict(
        names=["Logistics", "Freight", "Transport"], gm=(0.18, 0.24), sm=(0.02, 0.04),
        ga=(0.05, 0.07), rd=None, inventory_days=None, ar_days=(35, 55), ap_days=(25, 40),
        ppe_ratio=(0.50, 0.80), capex=(0.05, 0.08), da_rate=(0.08, 0.11),
        capex_note="trucks, trailers and warehouse automation"),
    "Medical devices": dict(
        names=["Medical", "Diagnostics", "Health"], gm=(0.56, 0.66), sm=(0.17, 0.22),
        ga=(0.07, 0.10), rd=(0.07, 0.11), inventory_days=(90, 140), ar_days=(55, 80), ap_days=(35, 55),
        ppe_ratio=(0.25, 0.40), capex=(0.04, 0.06), da_rate=(0.10, 0.14),
        capex_note="clean-room capacity and test equipment"),
}
# Invented words, so no name belongs to a real company.
NAME_STARTS = ["Quillon", "Ardentis", "Norvale", "Brightmoor", "Calderan", "Fenwyck", "Larkspire",
               "Ostrell", "Penhallow", "Redvane", "Tamsell", "Vantoria", "Wexmoor", "Ysolde",
               "Halvardi", "Corvane", "Merriton", "Ashgreve", "Kestly", "Durnwick"]


def tenths(millions):
    """$ millions -> whole tenths of a million (an int), so sums stay exact."""
    return int(round(millions * 10))


def build_model(rng):
    """One company's true accounts for FY2023-FY2025, in tenths of a million.

    Draws again until the company is profitable and cash-generative in both
    reported years, so every highlight has a meaningful % change.
    """
    while True:
        model = _try_model(rng)
        y25, y24 = model["years"]["FY2025"], model["years"]["FY2024"]
        profitable = all(y["net_income"] > 0 and y["cfo"] > 0 for y in (y25, y24))
        # every headline change at least 0.5%, so "rose" or "fell" is never ambiguous
        clear = all(abs(y25[k] / y24[k] - 1) >= 0.005 for k in ("revenue", "operating_income", "net_income", "cfo")) \
            if profitable else False
        if profitable and clear:
            return model


def _try_model(rng):
    u = rng.uniform
    sector = rng.choice(sorted(SECTORS))
    p = SECTORS[sector]
    company = f"{rng.choice(NAME_STARTS)} {rng.choice(p['names'])}"

    gm, sm, ga = u(*p["gm"]), u(*p["sm"]), u(*p["ga"])
    rd = u(*p["rd"]) if p["rd"] else None
    inv_days = u(*p["inventory_days"]) if p["inventory_days"] else None
    ar_days, ap_days = u(*p["ar_days"]), u(*p["ap_days"])
    da_rate, tax_rate, payout = u(*p["da_rate"]), u(0.20, 0.28), u(0.0, 0.5)
    interest_rate, std_share = u(0.04, 0.07), u(0.10, 0.30)

    revenue_24 = u(200, 4000)
    growth_25 = max(-0.25, min(0.35, rng.gauss(0.05, 0.10)))
    if abs(growth_25) < 0.01:
        growth_25 = 0.01 if growth_25 >= 0 else -0.01
    revenue_by_year = {
        "FY2023": revenue_24 / (1 + u(-0.05, 0.15)),
        "FY2024": revenue_24,
        "FY2025": revenue_24 * (1 + growth_25),
    }

    # Opening balance sheet (FY2023): retained earnings is the plug that makes it balance.
    r = revenue_by_year["FY2023"]
    cogs_m = r * (1 - gm)
    o = {
        "cash": tenths(r * u(0.04, 0.10)),
        "ar": tenths(r * ar_days / 365),
        "inventory": tenths(cogs_m * inv_days / 365) if inv_days else 0,
        "prepaid": tenths(r * u(0.01, 0.03)),
        "ppe": tenths(r * u(*p["ppe_ratio"])),
        "ap": tenths(cogs_m * ap_days / 365),
        "accrued": tenths(r * u(0.03, 0.06)),
    }
    debt = tenths(r * u(0.10, 0.40))
    o["std"] = round(debt * std_share)
    o["ltd"] = debt - o["std"]
    total_assets = o["cash"] + o["ar"] + o["inventory"] + o["prepaid"] + o["ppe"]
    o["share_capital"] = tenths(total_assets / 10 * u(0.05, 0.15))
    o["retained"] = total_assets - (o["ap"] + o["accrued"] + debt + o["share_capital"])
    years = {"FY2023": o}

    prev = o
    for year in ("FY2024", "FY2025"):
        r = revenue_by_year[year]
        g = gm + u(-0.015, 0.015)
        y = {"revenue": tenths(r), "cogs": tenths(r * (1 - g))}
        y["gross_profit"] = y["revenue"] - y["cogs"]
        y["sm"] = tenths(r * (sm + u(-0.005, 0.005)))
        y["ga"] = tenths(r * (ga + u(-0.005, 0.005)))
        y["rd"] = tenths(r * (rd + u(-0.005, 0.005))) if rd else 0
        y["da"] = round(prev["ppe"] * da_rate)
        y["total_opex"] = y["sm"] + y["ga"] + y["rd"] + y["da"]
        y["operating_income"] = y["gross_profit"] - y["total_opex"]
        prev_debt = prev["std"] + prev["ltd"]
        y["interest"] = round(prev_debt * interest_rate)
        y["other_income"] = tenths(r * u(-0.004, 0.004))
        y["pretax"] = y["operating_income"] - y["interest"] + y["other_income"]
        y["tax"] = round(y["pretax"] * tax_rate)
        y["net_income"] = y["pretax"] - y["tax"]

        # Balance sheet items driven by this year's activity
        cogs_m = y["cogs"] / 10
        y["ar"] = tenths(r * ar_days / 365)
        y["inventory"] = tenths(cogs_m * inv_days / 365) if inv_days else 0
        y["prepaid"] = tenths(r * u(0.01, 0.03))
        capex = tenths(r * u(*p["capex"]))
        y["ppe"] = prev["ppe"] + capex - y["da"]
        y["ap"] = tenths(cogs_m * ap_days / 365)
        y["accrued"] = tenths(r * u(0.03, 0.06))
        dividends = round(y["net_income"] * payout) if y["net_income"] > 0 else 0

        # Cash flow: profit, adjusted for non-cash items and working capital
        y["cf_net_income"], y["cf_da"] = y["net_income"], y["da"]
        y["d_ar"] = -(y["ar"] - prev["ar"])
        y["d_inv"] = -(y["inventory"] - prev["inventory"])
        y["d_ap"] = y["ap"] - prev["ap"]
        y["d_other"] = (y["accrued"] - prev["accrued"]) - (y["prepaid"] - prev["prepaid"])
        y["cfo"] = y["cf_net_income"] + y["cf_da"] + y["d_ar"] + y["d_inv"] + y["d_ap"] + y["d_other"]
        y["capex"] = -capex
        y["cfi"] = y["capex"]

        # Borrow more if cash would fall below 3% of revenue
        new_debt = prev_debt + round(prev_debt * u(-0.15, 0.15))
        floor = tenths(r * 0.03)
        cash_if = prev["cash"] + y["cfo"] + y["cfi"] + (new_debt - prev_debt) - dividends
        if cash_if < floor:
            new_debt += floor - cash_if
        y["debt_net"] = new_debt - prev_debt
        y["dividends"] = -dividends
        y["cff"] = y["debt_net"] + y["dividends"]
        y["net_change"] = y["cfo"] + y["cfi"] + y["cff"]
        y["cash_begin"] = prev["cash"]
        y["cash_end"] = y["cash_begin"] + y["net_change"]
        y["cash"] = y["cash_end"]

        y["std"] = round(new_debt * std_share)
        y["ltd"] = new_debt - y["std"]
        y["share_capital"] = prev["share_capital"]
        y["retained"] = prev["retained"] + y["net_income"] - dividends
        y["tca"] = y["cash"] + y["ar"] + y["inventory"] + y["prepaid"]
        y["total_assets"] = y["tca"] + y["ppe"]
        y["tcl"] = y["ap"] + y["accrued"] + y["std"]
        y["total_liabilities"] = y["tcl"] + y["ltd"]
        y["total_equity"] = y["share_capital"] + y["retained"]
        y["total_le"] = y["total_liabilities"] + y["total_equity"]
        years[year] = y
        prev = y

    return {
        "company": company, "sector": sector, "years": years,
        "has_rd": rd is not None, "has_inventory": inv_days is not None,
        "rates": {"interest_low": round(interest_rate * 100 - 0.4, 1),
                  "interest_high": round(interest_rate * 100 + 0.6, 1)},
        "capex_note": p["capex_note"],
    }


# ---------------------------------------------------------------- commentary

METRIC_NAMES = {
    "revenue": "Revenue",
    "operating_income": "Operating income",
    "net_income": "Net income",
    "cfo": "Net cash from operating activities",
}
UP_VERBS = ["rose", "grew", "climbed", "advanced", "increased"]
DOWN_VERBS = ["fell", "declined", "slipped", "contracted", "decreased"]
GROWTH_TEMPLATES = 5     # hard reports pick one of these at random


def growth_sentence(item):
    """Write a sentence about a metric's change from its facts.

    item: metric, direction ('up'/'down'), pct, value, prior, template, verb.
    Kept separate so plant_errors.py can change one fact and re-write the sentence.
    """
    name = METRIC_NAMES[item["metric"]]
    lower = name.lower()
    up = item["direction"] == "up"
    pct = f"{abs(item['pct']):.1f}%"
    val, prior = money(item["value"]), money(item["prior"])
    verb = (UP_VERBS if up else DOWN_VERBS)[item["verb"] % 5]
    t = item["template"]
    if t == "easy":
        return f"{name} {'increased' if up else 'decreased'} {pct} to {val}."
    if t == 0:
        return f"{name} {verb} {pct} to {val}."
    if t == 1:
        return f"At {val}, {lower} was {pct} {'higher' if up else 'lower'} than in FY2024."
    if t == 2:
        return f"{name} came in at {val}, {'up' if up else 'down'} {pct} from {prior} a year earlier."
    if t == 3:
        return f"Compared with FY2024, {lower} {verb} by {pct} to {val}."
    return f"{name} of {val} represented a {pct} {'increase' if up else 'decline'} on the prior year."


def write_sentence(item):
    kind = item["kind"]
    if kind == "growth":
        return growth_sentence(item)
    if kind == "margin":
        if item["template"] == "easy":
            return f"Gross margin was {item['value']:.1f}%, compared with {item['prior']:.1f}% in FY2024."
        word = "widened" if item["value"] >= item["prior"] else "narrowed"
        return f"Gross margin {word} to {item['value']:.1f}% from {item['prior']:.1f}%."
    if kind == "cash":
        if item["template"] == "easy":
            return f"The company ended the year with cash and cash equivalents of {money(item['value'])}."
        return f"Year-end cash stood at {money(item['value'])}."
    if kind == "dividends":
        if item["template"] == "easy":
            return f"Dividends paid totalled {money(item['value'])}."
        return f"Shareholders received dividends of {money(item['value'])} during the year."
    if kind == "non_gaap":
        return (f"Adjusted operating income, a non-GAAP measure that excludes restructuring costs of "
                f"{money(item['excluded'])}, was {money(item['value'])} (reconciled in {item['note_ref']}).")
    raise ValueError(kind)


# ---------------------------------------------------------------- the report

def as_millions(tenths_value):
    return round(tenths_value / 10, 1)


def build_report(model, rng, level, features=()):
    """The clean report (a dict) for one company model.

    features can include "restatement" and "non_gaap": true facts about the
    company that produce innocent look-alikes (see plant_errors.py).
    """
    hard = level != "easy"          # hard and expert use varied wording
    y25, y24 = model["years"]["FY2025"], model["years"]["FY2024"]
    skip = set()
    if not model["has_rd"]:
        skip.add("rd")
    if not model["has_inventory"]:
        skip |= {"inventory", "d_inv"}

    report = {"company": model["company"], "sector": model["sector"], "report_id": "R00"}
    for section, lines in (("IS", IS_LINES), ("BS", BS_LINES), ("CF", CF_LINES)):
        rows = []
        for key, label in lines:
            if key in skip:
                continue
            rows.append({"ref": f"{section}-{len(rows) + 1:02d}", "key": key, "label": label,
                         "values": [as_millions(y25[key]), as_millions(y24[key])], "styles": [None, None]})
        report[section] = rows

    statement = {(s, r["key"]): r for s in ("IS", "CF") for r in report[s]}
    report["HL"] = []
    for i, (key, label, source) in enumerate(HL_LINES, start=1):
        cur, prior = statement[source]["values"]
        report["HL"].append({"ref": f"HL-{i}", "key": key, "label": label, "values": [cur, prior],
                             "styles": [None, None], "change": round((cur / prior - 1) * 100, 1)})

    # ---- notes (written first: the commentary may point at one)
    notes = [{"kind": "rounding", "text": "Amounts are rounded to one decimal place, so totals may not add exactly."}]
    restructuring = None
    if "restatement" in features:
        moved = round(y24["sm"] * rng.uniform(0.04, 0.10))
        notes.append({"kind": "restatement", "text": (
            f"FY2024 figures are restated: freight costs of {money(moved / 10)} were reclassified from selling "
            f"and marketing to cost of sales. As previously reported, FY2024 cost of sales was "
            f"{money((y24['cogs'] - moved) / 10)} and selling and marketing was {money((y24['sm'] + moved) / 10)}.")})
    if "non_gaap" in features:
        restructuring = round(y25["ga"] * rng.uniform(0.05, 0.15))
        adjusted = y25["operating_income"] + restructuring
        notes.append({"kind": "non_gaap", "text": (
            f"Adjusted operating income is a non-GAAP measure: operating income of {money(y25['operating_income'] / 10)} "
            f"plus restructuring costs of {money(restructuring / 10)} (included in general and administrative "
            f"expenses) equals {money(adjusted / 10)}.")})
    fillers = [
        f"Borrowings are unsecured and carry fixed interest rates between {model['rates']['interest_low']:.1f}% "
        f"and {model['rates']['interest_high']:.1f}%.",
        "The company operates in one reportable segment.",
        f"Capital expenditures relate mainly to {model['capex_note']}.",
        "Revenue is recognised when control of goods or services passes to the customer.",
    ]
    if model["has_inventory"]:
        fillers.append("Inventories are stated at the lower of cost and net realisable value.")
    rng.shuffle(fillers)
    notes += [{"kind": "filler", "text": t} for t in fillers[: (3 if hard else 1)]]
    if hard:
        rng.shuffle(notes)
    for i, note in enumerate(notes, start=1):
        note["ref"] = f"NT-{i}"
    report["NT"] = notes

    # ---- management commentary, written from the numbers
    items = []
    for metric in ("revenue", "operating_income", "net_income", "cfo"):
        hl = next(r for r in report["HL"] if r["key"] == metric)
        items.append({"kind": "growth", "metric": metric, "direction": "up" if hl["change"] >= 0 else "down",
                      "pct": abs(hl["change"]), "value": hl["values"][0], "prior": hl["values"][1],
                      "template": rng.randrange(GROWTH_TEMPLATES) if hard else "easy",
                      "verb": rng.randrange(5)})
    revenue = statement[("IS", "revenue")]["values"]
    gross = statement[("IS", "gross_profit")]["values"]
    style = "hard" if hard else "easy"
    items.append({"kind": "margin", "metric": "gross_margin", "template": style,
                  "value": round(gross[0] / revenue[0] * 100, 1), "prior": round(gross[1] / revenue[1] * 100, 1)})
    items.append({"kind": "cash", "metric": "cash", "template": style, "value": as_millions(y25["cash"])})
    items.append({"kind": "dividends", "metric": "dividends", "template": style,
                  "value": as_millions(-y25["dividends"])})
    if restructuring is not None:
        note_ref = next(n["ref"] for n in notes if n["kind"] == "non_gaap")
        items.append({"kind": "non_gaap", "metric": "adjusted_operating_income", "template": style,
                      "excluded": restructuring / 10, "value": (y25["operating_income"] + restructuring) / 10,
                      "note_ref": note_ref})
    if hard:
        rng.shuffle(items)
    for i, item in enumerate(items, start=1):
        item["ref"] = f"MC-{i}"
        item["text"] = write_sentence(item)
    report["MC"] = items
    return report


def true_values(model):
    """Every line of the model in $ millions, for the answer key folder."""
    return {year: {k: as_millions(v) for k, v in values.items()} for year, values in model["years"].items()}


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Print one clean, synthetic annual report.")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--level", choices=["easy", "hard", "expert"], default="easy")
    args = parser.parse_args()
    rng = random.Random(f"sample-{args.level}-{args.seed}")
    report = build_report(build_model(rng), rng, args.level)
    print(render(report))


if __name__ == "__main__":
    main()
