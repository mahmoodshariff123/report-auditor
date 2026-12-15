"""
accounting.py - the rules every honest set of accounts obeys.

A report is internally consistent when all of these hold:

  * every total equals the sum of its lines         (Total assets = ...)
  * the balance sheet balances                      (assets = liabilities + equity)
  * the statements agree with each other            (net income, cash, D&A, ...)
  * year-on-year changes on the cash flow statement match the balance sheet

These "identities" are plain domain knowledge, the kind an analyst keeps in a
spreadsheet. Two files use them:

  * plant_errors.py, to work out which lines a planted error affects;
  * rule_checker.py, the rule-based baseline detector.

Neither the identities nor this file ever see the answer key.
"""

from dataclasses import dataclass

TOLERANCE = 0.2        # $ millions: a gap this small is rounding, not an error
PCT_TOLERANCE = 0.15   # percentage points, for stated % changes and margins

# (key, label) in the order they appear. Keys are internal names; detectors only see labels.
IS_LINES = [
    ("revenue", "Revenue"),
    ("cogs", "Cost of sales"),
    ("gross_profit", "Gross profit"),
    ("sm", "Selling and marketing"),
    ("ga", "General and administrative"),
    ("rd", "Research and development"),
    ("da", "Depreciation and amortisation"),
    ("total_opex", "Total operating expenses"),
    ("operating_income", "Operating income"),
    ("interest", "Interest expense"),
    ("other_income", "Other income (expense), net"),
    ("pretax", "Income before tax"),
    ("tax", "Income tax expense"),
    ("net_income", "Net income"),
]
BS_LINES = [
    ("cash", "Cash and cash equivalents"),
    ("ar", "Accounts receivable"),
    ("inventory", "Inventory"),
    ("prepaid", "Prepaid expenses and other current assets"),
    ("tca", "Total current assets"),
    ("ppe", "Property, plant and equipment, net"),
    ("total_assets", "Total assets"),
    ("ap", "Accounts payable"),
    ("accrued", "Accrued liabilities"),
    ("std", "Short-term borrowings"),
    ("tcl", "Total current liabilities"),
    ("ltd", "Long-term borrowings"),
    ("total_liabilities", "Total liabilities"),
    ("share_capital", "Share capital"),
    ("retained", "Retained earnings"),
    ("total_equity", "Total equity"),
    ("total_le", "Total liabilities and equity"),
]
CF_LINES = [
    ("cf_net_income", "Net income"),
    ("cf_da", "Depreciation and amortisation"),
    ("d_ar", "Change in accounts receivable"),
    ("d_inv", "Change in inventory"),
    ("d_ap", "Change in accounts payable"),
    ("d_other", "Other operating items, net"),
    ("cfo", "Net cash from operating activities"),
    ("capex", "Capital expenditures"),
    ("cfi", "Net cash used in investing activities"),
    ("debt_net", "Borrowings, net of repayments"),
    ("dividends", "Dividends paid"),
    ("cff", "Net cash from financing activities"),
    ("net_change", "Net change in cash"),
    ("cash_begin", "Cash at beginning of year"),
    ("cash_end", "Cash at end of year"),
]
# Highlights rows: (key, label, the statement and line they repeat)
HL_LINES = [
    ("revenue", "Revenue", ("IS", "revenue")),
    ("operating_income", "Operating income", ("IS", "operating_income")),
    ("net_income", "Net income", ("IS", "net_income")),
    ("cfo", "Net cash from operating activities", ("CF", "cfo")),
]

LINES = {"IS": IS_LINES, "BS": BS_LINES, "CF": CF_LINES, "HL": [(k, label) for k, label, _ in HL_LINES]}
LABEL_TO_KEY = {section: {label: key for key, label in lines} for section, lines in LINES.items()}
KEY_TO_LABEL = {section: {key: label for key, label in lines} for section, lines in LINES.items()}

YEAR_NAMES = ("FY2025", "FY2024")


@dataclass
class Identity:
    """result = sum(coef * term). Cells are (section, key, column)."""
    name: str
    kind: str          # the error type a violation looks like
    result: tuple
    terms: list

    def cells(self):
        return [self.result] + [cell for _, cell in self.terms]


def build_identities(present):
    """All identities whose lines exist in this report. present = {(section, key), ...}."""
    found = []

    def add(name, kind, result, terms):
        cells = [result] + [cell for _, cell in terms]
        if all((sec, key) in present for sec, key, _ in cells):
            found.append(Identity(name, kind, result, terms))

    def plus(section, keys, col):
        return [(1, (section, k, col)) for k in keys if (section, k) in present]

    for col in (0, 1):
        y = YEAR_NAMES[col]
        IS = lambda k: ("IS", k, col)
        BS = lambda k: ("BS", k, col)
        CF = lambda k: ("CF", k, col)
        # income statement
        add(f"Gross profit = revenue - cost of sales ({y})", "total_mismatch",
            IS("gross_profit"), [(1, IS("revenue")), (-1, IS("cogs"))])
        add(f"Total operating expenses = sum of expense lines ({y})", "total_mismatch",
            IS("total_opex"), plus("IS", ["sm", "ga", "rd", "da"], col))
        add(f"Operating income = gross profit - operating expenses ({y})", "total_mismatch",
            IS("operating_income"), [(1, IS("gross_profit")), (-1, IS("total_opex"))])
        add(f"Income before tax = operating income - interest + other ({y})", "total_mismatch",
            IS("pretax"), [(1, IS("operating_income")), (-1, IS("interest")), (1, IS("other_income"))])
        add(f"Net income = income before tax - tax ({y})", "total_mismatch",
            IS("net_income"), [(1, IS("pretax")), (-1, IS("tax"))])
        # balance sheet
        add(f"Total current assets = sum of current assets ({y})", "total_mismatch",
            BS("tca"), plus("BS", ["cash", "ar", "inventory", "prepaid"], col))
        add(f"Total assets = current assets + PP&E ({y})", "total_mismatch",
            BS("total_assets"), [(1, BS("tca")), (1, BS("ppe"))])
        add(f"Total current liabilities = sum of current liabilities ({y})", "total_mismatch",
            BS("tcl"), plus("BS", ["ap", "accrued", "std"], col))
        add(f"Total liabilities = current liabilities + long-term borrowings ({y})", "total_mismatch",
            BS("total_liabilities"), [(1, BS("tcl")), (1, BS("ltd"))])
        add(f"Total equity = share capital + retained earnings ({y})", "total_mismatch",
            BS("total_equity"), [(1, BS("share_capital")), (1, BS("retained"))])
        add(f"Total liabilities and equity = liabilities + equity ({y})", "total_mismatch",
            BS("total_le"), [(1, BS("total_liabilities")), (1, BS("total_equity"))])
        add(f"Balance sheet balances: assets = liabilities + equity ({y})", "balance_sheet_imbalance",
            BS("total_assets"), [(1, BS("total_le"))])
        # cash flow statement
        add(f"Operating cash flow = sum of operating lines ({y})", "total_mismatch",
            CF("cfo"), plus("CF", ["cf_net_income", "cf_da", "d_ar", "d_inv", "d_ap", "d_other"], col))
        add(f"Investing cash flow = capital expenditures ({y})", "total_mismatch",
            CF("cfi"), [(1, CF("capex"))])
        add(f"Financing cash flow = borrowings + dividends ({y})", "total_mismatch",
            CF("cff"), [(1, CF("debt_net")), (1, CF("dividends"))])
        add(f"Net change in cash = operating + investing + financing ({y})", "total_mismatch",
            CF("net_change"), [(1, CF("cfo")), (1, CF("cfi")), (1, CF("cff"))])
        add(f"Closing cash = opening cash + net change ({y})", "total_mismatch",
            CF("cash_end"), [(1, CF("cash_begin")), (1, CF("net_change"))])
        # statements agree with each other
        add(f"Net income: cash flow statement = income statement ({y})", "net_income_mismatch",
            CF("cf_net_income"), [(1, IS("net_income"))])
        add(f"D&A: cash flow statement = income statement ({y})", "cross_statement_mismatch",
            CF("cf_da"), [(1, IS("da"))])
        add(f"Closing cash = balance sheet cash ({y})", "cross_statement_mismatch",
            CF("cash_end"), [(1, BS("cash"))])
        for key, _, (sec, line) in HL_LINES:
            add(f"Highlights {key} = {sec} ({y})", "cross_statement_mismatch",
                ("HL", key, col), [(1, (sec, line, col))])

    # Changes during FY2025 need both balance sheets, so only column 0 has them.
    add("Opening cash FY2025 = balance sheet cash FY2024", "cross_statement_mismatch",
        ("CF", "cash_begin", 0), [(1, ("BS", "cash", 1))])
    add("Change in receivables = -(AR FY2025 - AR FY2024)", "cross_statement_mismatch",
        ("CF", "d_ar", 0), [(-1, ("BS", "ar", 0)), (1, ("BS", "ar", 1))])
    add("Change in inventory = -(inventory FY2025 - inventory FY2024)", "cross_statement_mismatch",
        ("CF", "d_inv", 0), [(-1, ("BS", "inventory", 0)), (1, ("BS", "inventory", 1))])
    add("Change in payables = AP FY2025 - AP FY2024", "cross_statement_mismatch",
        ("CF", "d_ap", 0), [(1, ("BS", "ap", 0)), (-1, ("BS", "ap", 1))])
    add("Other operating items = change in accrued - change in prepaid", "cross_statement_mismatch",
        ("CF", "d_other", 0), [(1, ("BS", "accrued", 0)), (-1, ("BS", "accrued", 1)),
                               (-1, ("BS", "prepaid", 0)), (1, ("BS", "prepaid", 1))])
    add("Net borrowings = change in total borrowings", "cross_statement_mismatch",
        ("CF", "debt_net", 0), [(1, ("BS", "std", 0)), (1, ("BS", "ltd", 0)),
                                (-1, ("BS", "std", 1)), (-1, ("BS", "ltd", 1))])
    add("Retained earnings roll forward: RE FY2024 + net income - dividends", "cross_statement_mismatch",
        ("BS", "retained", 0), [(1, ("BS", "retained", 1)), (1, ("IS", "net_income", 0)), (1, ("CF", "dividends", 0))])
    add("PP&E roll forward: PP&E FY2024 + capex - D&A", "cross_statement_mismatch",
        ("BS", "ppe", 0), [(1, ("BS", "ppe", 1)), (-1, ("CF", "capex", 0)), (-1, ("IS", "da", 0))])
    return found


# ---------------------------------------------------------------- reading values

def cells_from_report(report):
    """{(section, key): {"ref", "values"}} from a structured report (dict)."""
    return {(sec, row["key"]): row for sec in ("HL", "IS", "BS", "CF") for row in report[sec]}


def cells_from_parsed(parsed):
    """Same, from a parsed Markdown report: labels are mapped back to keys."""
    cells = {}
    for ref, row in parsed["rows"].items():
        key = LABEL_TO_KEY.get(row["section"], {}).get(row["label"])
        if key:
            cells[(row["section"], key)] = {"ref": ref, "values": row["values"], "change": row["change"]}
    return cells


def value(cells, cell):
    section, key, col = cell
    return cells[(section, key)]["values"][col]


def gap(identity, cells):
    """result - sum(terms); None if a value is missing."""
    try:
        total = sum(coef * value(cells, cell) for coef, cell in identity.terms)
        return value(cells, identity.result) - total
    except TypeError:
        return None


def violations(cells, tolerance=TOLERANCE):
    """Identities that fail by more than the tolerance: [(identity, gap), ...]."""
    present = set(cells)
    out = []
    for identity in build_identities(present):
        g = gap(identity, cells)
        if g is not None and abs(g) > tolerance + 1e-9:
            out.append((identity, g))
    return out


def pct_change(current, prior):
    if current is None or prior is None or prior <= 0 or current <= 0:
        return None
    return (current / prior - 1) * 100


def refs_of(identity, cells):
    """The report refs an identity touches, result first, without repeats."""
    seen = []
    for section, key, _ in identity.cells():
        ref = cells[(section, key)]["ref"]
        if ref not in seen:
            seen.append(ref)
    return seen
