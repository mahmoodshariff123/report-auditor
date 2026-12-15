"""
report_format.py - turn a report into text, and text back into numbers.

Every report is first built as a Python dict (see make_reports.py). This file
renders it as Markdown, which is the ONLY thing the detectors get to read.
The rule-based checker then parses that Markdown back into numbers, exactly
as a human analyst would re-key a PDF into a spreadsheet.

Every line of the report carries a short reference ("ref") such as IS-07:

    HL = highlights table        IS = income statement
    BS = balance sheet           CF = cash flow statement
    MC = management commentary   NT = notes

Detectors point at refs when they report an error, so findings can be
matched to the answer key without guessing.
"""

import re

YEARS = ("FY2025", "FY2024")          # column 0 = current year, column 1 = prior year
TABLES = ("HL", "IS", "BS", "CF")
TITLES = {
    "HL": "Highlights",
    "IS": "Income statement",
    "BS": "Balance sheet (as at 31 December)",
    "CF": "Cash flow statement",
}


# ---------------------------------------------------------------- formatting

def fmt_amount(value, style=None):
    """1234.5 -> '1,234.5'; -12.3 -> '(12.3)'. style='thousands' drops the decimal."""
    if value is None:
        return "n/m"
    text = f"{abs(value):,.0f}" if style == "thousands" else f"{abs(value):,.1f}"
    return f"({text})" if value < 0 else text


def fmt_pct(value):
    return "n/m" if value is None else f"{value:+.1f}%"


def money(value):
    """Amount for a sentence: 1234.5 -> '$1,234.5 million'."""
    return f"${abs(value):,.1f} million"


# ---------------------------------------------------------------- rendering

def render(report):
    """The report as Markdown text: what every detector reads."""
    out = [
        f"# {report['company']} - Annual report extract, {YEARS[0]}",
        "",
        f"Report {report['report_id']} | Sector: {report['sector']} | Fictional company, synthetic data",
        "All amounts in $ millions unless stated otherwise. The financial year ends on 31 December.",
    ]
    for section in ("HL", "MC", "IS", "BS", "CF", "NT"):
        if section == "MC":
            out += ["", "## Management commentary", ""]
            out += [f"- [{s['ref']}] {s['text']}" for s in report["MC"]]
            continue
        if section == "NT":
            out += ["", "## Notes", ""]
            out += [f"- [{n['ref']}] {n['text']}" for n in report["NT"]]
            continue
        out += ["", f"## {TITLES[section]}", ""]
        if section == "HL":
            out += [f"| Ref | Measure | {YEARS[0]} | {YEARS[1]} | Change |", "|---|---|---:|---:|---:|"]
        else:
            out += [f"| Ref | Line item | {YEARS[0]} | {YEARS[1]} |", "|---|---|---:|---:|"]
        for row in report[section]:
            styles = row.get("styles", [None, None])
            cells = [fmt_amount(v, s) for v, s in zip(row["values"], styles)]
            line = f"| {row['ref']} | {row['label']} | {cells[0]} | {cells[1]} |"
            if section == "HL":
                line += f" {fmt_pct(row['change'])} |"
            out.append(line)
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- parsing

ROW = re.compile(r"^\| ((?:HL|IS|BS|CF)-\d+) \| (.+?) \| (.+?) \| (.+?) \|(?: (.+?) \|)?\s*$")
BULLET = re.compile(r"^- \[((?:MC|NT)-\d+)\] (.+)$")
REPORT_ID = re.compile(r"^Report (\S+) \|")


def parse_number(text):
    """'1,234.5' -> 1234.5; '(12.3)' -> -12.3; '+8.3%' -> 8.3; 'n/m' -> None."""
    text = text.strip()
    if text in ("n/m", "-", ""):
        return None
    negative = text.startswith("(") and text.endswith(")")
    cleaned = re.sub(r"[(),%+$\s]", "", text)
    try:
        number = float(cleaned)
    except ValueError:
        return None
    return -number if negative else number


def parse(text):
    """Read a rendered report back into numbers.

    Returns {"report_id", "rows": {ref: {...}}, "sentences": {ref: text}}.
    """
    report_id, rows, sentences = None, {}, {}
    for line in text.splitlines():
        if report_id is None and (m := REPORT_ID.match(line)):
            report_id = m.group(1)
        elif m := ROW.match(line):
            ref, label, current, prior, change = m.groups()
            rows[ref] = {
                "section": ref[:2],
                "label": label.strip(),
                "values": [parse_number(current), parse_number(prior)],
                "raw": [current.strip(), prior.strip()],
                "change": parse_number(change) if change else None,
            }
        elif m := BULLET.match(line):
            sentences[m.group(1)] = m.group(2).strip()
    return {"report_id": report_id, "rows": rows, "sentences": sentences}


def numbers_in(text):
    """All numbers written in a sentence: '$1,234.5 million, up 8.3%' -> [1234.5, 8.3]."""
    return [float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text)]
