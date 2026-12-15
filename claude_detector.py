"""
claude_detector.py - Detectors (b) and (c): Claude reviews a report.

Two modes, identical except for ONE thing, so any difference in the results
comes from that thing:

    claude        Claude reads the report and reports errors (no tools
                  except submit_findings)
    claude_calc   the same, plus a calculator tool for exact arithmetic

The agent loop (manual, so every step is logged and capped):
    1. Send the report, the instructions and the tools.
    2. Claude replies with tool calls: calculate (we run it here, safely)
       or submit_findings (its final answer).
    3. Send back calculator results; repeat until it submits.

Claude never sees the answer key or the true values: only the report text.

Run it with:   python claude_detector.py data/easy/seed_001 --calculator
It prints a cost estimate and stops; add --yes to spend money.
"""

import argparse
import json
import os
import sys
from pathlib import Path

import calculator

MODEL = "claude-opus-5-5"
EFFORT = "medium"      # how hard Claude thinks: low, medium, high, xhigh or max (set explicitly)
MAX_TOKENS = 16000     # the most Claude may write in one reply
MAX_TURNS = 12         # safety limit for the calculator loop
KEY_FILE = Path.home() / ".fraud-detective" / "anthropic_api_key.txt"   # saved by the Fraud Detective project

# US$ per million tokens: input, output, cache read. Cache writes cost 1.25 x input.
PRICES = {
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
}
# Models that support server-side fallbacks (if Claude declines, another model answers).
FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5"}
# Rough tokens per report, used only for the estimate printed BEFORE a paid run.
# (input, cache_write, cache_read, output), measured in the 2-report Opus pilot.
ESTIMATE_TOKENS = {"claude": (3400, 0, 0, 1800), "claude_calc": (10, 5000, 4000, 900)}

ERROR_TYPES = ["total_mismatch", "net_income_mismatch", "balance_sheet_imbalance",
               "commentary_contradiction", "wrong_percentage", "units_mixup", "other"]

SYSTEM_PROMPT = """You review company annual reports for errors before they are published.

You will get one report extract: highlights, management commentary, income statement, balance sheet, cash flow statement and notes, for FY2025 and FY2024. Every line has a reference such as IS-07 or MC-3. All amounts are in $ millions unless stated otherwise.

Find the places where the report contradicts itself. These kinds of errors occur:
- total_mismatch: a total or subtotal that does not equal the sum of its lines
- net_income_mismatch: net income differs between the income statement and the cash flow statement
- balance_sheet_imbalance: total assets do not equal total liabilities and equity
- commentary_contradiction: the commentary states something the tables contradict, such as growth when the figure fell
- wrong_percentage: a stated percentage change or margin that does not match the figures
- units_mixup: a figure given in thousands where the report uses millions, or the reverse
- other: any other internal inconsistency

These are not errors, so do not report them:
- gaps of up to 0.2 between a total and the sum of its lines, which come from rounding
- prior-year figures that were restated, when a note explains the restatement
- clearly labelled non-GAAP measures (such as adjusted figures), which may differ from the statements

A report may contain no errors, one, or several. Report an error only when you can point to the figures that show it. Report each error once, even if it shows up in several places, and give the refs of every line involved.

For every finding, list in values_cited the figures you relied on, exactly as printed in the report, each with the ref of the line where it appears.

When you have finished, call submit_findings once with all your findings (an empty list if the report has no errors)."""

CALCULATOR_PROMPT = """

You have a calculate tool for exact arithmetic. Use it to check totals, cross-statement figures and percentages instead of working them out in your head. You can send many expressions in one call."""

FINDINGS_SCHEMA = {
    "type": "object",
    "properties": {
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "refs": {"type": "array", "items": {"type": "string"},
                             "description": "Refs of every line involved, e.g. IS-07, CF-01, MC-3."},
                    "error_type": {"type": "string", "enum": ERROR_TYPES},
                    "explanation": {"type": "string", "description": "One or two sentences with the figures."},
                    "values_cited": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"ref": {"type": "string"}, "value": {"type": "number"}},
                            "required": ["ref", "value"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["refs", "error_type", "explanation", "values_cited"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["findings"],
    "additionalProperties": False,
}

SUBMIT_TOOL = {
    "name": "submit_findings",
    "description": "Submit every error you found in the report, or an empty list if there are none. "
                   "Call it exactly once, when your review is complete.",
    "strict": True,
    "input_schema": FINDINGS_SCHEMA,
}
CALCULATE_TOOL = {
    "name": "calculate",
    "description": "Evaluate arithmetic expressions exactly and get each result back. Supports numbers, "
                   "+ - * / ** and brackets, and round(), abs(), sum([...]), min(), max(). Write numbers "
                   "without thousands separators, e.g. '120.4 + 33.1 + 12.0' or '(1234.5 / 1140.2 - 1) * 100'.",
    "strict": True,
    "input_schema": {
        "type": "object",
        "properties": {"expressions": {"type": "array", "items": {"type": "string"}}},
        "required": ["expressions"],
        "additionalProperties": False,
    },
}


def load_saved_key():
    """If this terminal has no key set, use the one saved by Fraud Detective's set_key.py (if any)."""
    if not os.environ.get("ANTHROPIC_API_KEY") and KEY_FILE.exists():
        os.environ["ANTHROPIC_API_KEY"] = KEY_FILE.read_text(encoding="utf-8").strip()


def add_usage(totals, usage):
    totals["input"] += getattr(usage, "input_tokens", 0) or 0
    totals["output"] += getattr(usage, "output_tokens", 0) or 0
    totals["cache_write"] += getattr(usage, "cache_creation_input_tokens", 0) or 0
    totals["cache_read"] += getattr(usage, "cache_read_input_tokens", 0) or 0


def cost_usd(totals, model=MODEL):
    price_in, price_out, price_cache_read = PRICES[model]
    dollars = (price_in * (totals["input"] + 1.25 * totals["cache_write"])
               + price_cache_read * totals["cache_read"] + price_out * totals["output"]) / 1_000_000
    return round(dollars, 4)


def estimate_cost(detector, n_reports, model=MODEL):
    i, w, r, o = ESTIMATE_TOKENS[detector]
    return n_reports * cost_usd({"input": i, "cache_write": w, "cache_read": r, "output": o}, model)


def clean_findings(raw):
    """Keep only well-formed findings (strict tools make this a formality)."""
    out = []
    for f in (raw or {}).get("findings", []) if isinstance(raw, dict) else []:
        if not isinstance(f, dict):
            continue
        cited = []
        for c in f.get("values_cited") or []:
            if isinstance(c, dict) and isinstance(c.get("value"), (int, float)):
                cited.append({"ref": str(c.get("ref", "")).strip().upper(), "value": c["value"]})
        error_type = f.get("error_type")
        out.append({
            "refs": [str(r).strip().upper() for r in f.get("refs") or []],
            "error_type": error_type if error_type in ERROR_TYPES else "other",
            "explanation": str(f.get("explanation", "")),
            "values_cited": cited,
        })
    return out


def review(report_text, client, calculator_on=False, model=MODEL, effort=EFFORT, log=print):
    """Let Claude review one report. Returns findings plus a log of every step and the cost."""
    tools = [CALCULATE_TOOL, SUBMIT_TOOL] if calculator_on else [SUBMIT_TOOL]
    system = SYSTEM_PROMPT + (CALCULATOR_PROMPT if calculator_on else "")
    messages = [{"role": "user", "content": f"Please review this report.\n\n<report>\n{report_text}</report>"}]
    totals = {"input": 0, "output": 0, "cache_write": 0, "cache_read": 0}
    steps, served_by = [], set()
    reminded, turn = False, 0

    def record(kind, text):
        steps.append({"kind": kind, "text": text})
        log(f"  [{kind}] {text if len(text) < 300 else text[:300] + ' ...'}")

    def finish(findings=None, error=None):
        return {"findings": findings or [], "error": error, "steps": steps, "turns": turn + 1,
                "tokens": totals, "cost_usd": cost_usd(totals, model), "model": model,
                "effort": effort, "served_by": sorted(served_by)}

    for turn in range(MAX_TURNS):
        request = dict(model=model, max_tokens=MAX_TOKENS, system=system, tools=tools, messages=messages,
                       thinking={"type": "adaptive", "display": "summarized"},
                       output_config={"effort": effort})
        if calculator_on:
            request["cache_control"] = {"type": "ephemeral"}   # re-sent history is billed at the cache price
        if model in FALLBACK_MODELS:
            request["betas"] = ["server-side-fallback-2026-07-01"]
            request["fallbacks"] = "default"                    # if Claude declines, another model answers
        response = client.beta.messages.create(**request)
        add_usage(totals, response.usage)
        served_by.add(getattr(response, "model", model))

        if response.stop_reason == "refusal":
            return finish(error="Claude declined this request.")
        if response.stop_reason == "max_tokens":
            return finish(error="Reply was cut off (max_tokens).")

        for block in response.content:
            if block.type == "thinking" and getattr(block, "thinking", ""):
                record("thinking", block.thinking.strip())
            elif block.type == "text" and block.text.strip():
                record("says", block.text.strip())

        messages.append({"role": "assistant", "content": response.content})   # keep the whole reply
        calls = [b for b in response.content if b.type == "tool_use"]
        if not calls:
            if reminded:
                return finish(error="Claude stopped without submitting findings.")
            reminded = True
            messages.append({"role": "user", "content": "Please finish by calling submit_findings."})
            continue

        results, submitted = [], None
        for call in calls:
            if call.name == "submit_findings":
                submitted = clean_findings(call.input)
                record("submit", f"{len(submitted)} finding(s)")
                continue
            if call.name == "calculate" and calculator_on:
                expressions = call.input.get("expressions") if isinstance(call.input, dict) else None
                output, is_error = calculator.run(expressions)
                record("calculate", output)
            else:
                output, is_error = f"Error: unknown tool {call.name}", True
                record("error", output)
            results.append({"type": "tool_result", "tool_use_id": call.id, "content": output, "is_error": is_error})
        if submitted is not None:
            return finish(findings=submitted)
        messages.append({"role": "user", "content": results})

    return finish(error=f"No findings submitted after {MAX_TURNS} turns.")


def make_client():
    import anthropic   # imported here, so the offline tests and the demo run without it
    load_saved_key()
    return anthropic.Anthropic()   # finds ANTHROPIC_API_KEY or an `ant auth login` sign-in by itself


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from plant_errors import load_reports
    parser = argparse.ArgumentParser(description="Let Claude review the reports in one batch folder.")
    parser.add_argument("folder")
    parser.add_argument("--calculator", action="store_true", help="give Claude the calculator tool")
    parser.add_argument("--reports", nargs="*", help="only these report ids, e.g. R01 R02")
    parser.add_argument("--model", default=MODEL, choices=sorted(PRICES))
    parser.add_argument("--effort", default=EFFORT, choices=["low", "medium", "high", "xhigh", "max"])
    parser.add_argument("--yes", action="store_true", help="really call the API (costs money)")
    args = parser.parse_args()

    folder = Path(args.folder)
    detector = "claude_calc" if args.calculator else "claude"
    reports = load_reports(folder)
    if args.reports:
        reports = {rid: t for rid, t in reports.items() if rid in args.reports}
    estimate = estimate_cost(detector, len(reports), args.model)
    print(f"{detector} on {len(reports)} report(s) with {args.model} (effort {args.effort}): "
          f"estimated cost about ${estimate:.2f}")
    if not args.yes:
        print("Nothing was sent. Add --yes to run it.")
        return

    import anthropic
    client = make_client()
    out_file = folder / f"findings_{detector}.json"
    results = json.loads(out_file.read_text(encoding="utf-8")) if out_file.exists() else {}
    for rid, text in reports.items():
        print(f"\n=== {rid} ===")
        try:
            results[rid] = review(text, client, args.calculator, args.model, args.effort)
        except anthropic.AuthenticationError:
            print("The API rejected the key. Create a new key and save it again.")
            break
        except (anthropic.APIStatusError, anthropic.APIConnectionError) as error:
            print(f"API problem, stopping: {error}")
            break
        out_file.write_text(json.dumps(results, indent=2), encoding="utf-8")   # save after every report
        r = results[rid]
        print(f"  -> {len(r['findings'])} finding(s), {r['turns']} turn(s), ${r['cost_usd']:.3f}")
    print(f"\nSaved to {out_file}. Score it: python score.py {folder} {detector}")


if __name__ == "__main__":
    main()
