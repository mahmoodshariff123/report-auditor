"""
Offline tests: check the whole benchmark works WITHOUT calling the Claude API.

A FakeClaude plays back replies written by hand, in the same shape as the
real API. So the agent loop, the calculator, the scorer and the demo are
all tested for free.

Run with:   python -m unittest discover tests -v
"""

import json
import random
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import accounting                      # noqa: E402
import calculator                      # noqa: E402
import claude_detector                 # noqa: E402
import experiments                     # noqa: E402
import make_reports                    # noqa: E402
import plant_errors                    # noqa: E402
import rule_checker                    # noqa: E402
import score                           # noqa: E402
from report_format import parse, render  # noqa: E402


# ---- replies shaped like the real API's ------------------------------------------

def usage(i=1000, o=200):
    return SimpleNamespace(input_tokens=i, output_tokens=o, cache_creation_input_tokens=0, cache_read_input_tokens=0)


def reply(*blocks, stop_reason="tool_use"):
    return SimpleNamespace(content=list(blocks), stop_reason=stop_reason, usage=usage(), model="claude-opus-5-5")


def thinking(text):
    return SimpleNamespace(type="thinking", thinking=text)


def tool(call_id, name, **tool_input):
    return SimpleNamespace(type="tool_use", id=call_id, name=name, input=tool_input)


FINDING = {"refs": ["IS-07"], "error_type": "total_mismatch", "explanation": "Opex lines add to 290.7, not 300.0.",
           "values_cited": [{"ref": "IS-07", "value": 300.0}]}


class FakeClaude:
    """Stands in for anthropic.Anthropic(). Plays back scripted replies and keeps every request."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **request):
        self.requests.append({**request, "messages": list(request["messages"])})
        return self.replies.pop(0)


def quiet(_line):
    pass


# ---- the reports ------------------------------------------------------------------

class TestReports(unittest.TestCase):
    def test_clean_reports_obey_every_accounting_identity(self):
        for level in ("easy", "hard"):
            for seed in range(40):
                rng = random.Random(seed)
                report = make_reports.build_report(make_reports.build_model(rng), rng, level,
                                                   {"restatement", "non_gaap"})
                cells = accounting.cells_from_report(report)
                self.assertEqual(accounting.violations(cells, tolerance=0.0001), [], f"{level} {seed}")

    def test_text_round_trip_keeps_every_number(self):
        rng = random.Random(3)
        report = make_reports.build_report(make_reports.build_model(rng), rng, "hard")
        parsed = parse(render(report))
        for section in ("IS", "BS", "CF", "HL"):
            for row in report[section]:
                self.assertEqual(parsed["rows"][row["ref"]]["values"], row["values"])
        self.assertEqual(len(parsed["sentences"]), len(report["MC"]) + len(report["NT"]))

    def test_same_seed_same_batch_and_different_seeds_differ(self):
        a, b = plant_errors.build_batch(4, "hard"), plant_errors.build_batch(4, "hard")
        self.assertEqual(a["reports"], b["reports"])
        self.assertEqual(a["key"], b["key"])
        self.assertNotEqual(a["reports"], plant_errors.build_batch(5, "hard")["reports"])

    def test_planted_reports_are_not_found_by_position(self):
        positions = set()
        for seed in range(1, 11):
            key = plant_errors.build_batch(seed, "easy")["key"]
            positions.add(tuple(rid for rid, r in key["reports"].items() if r["errors"]))
        self.assertGreater(len(positions), 5)

    def test_reports_do_not_leak_the_key(self):
        batch = plant_errors.build_batch(1, "hard")
        for text in batch["reports"].values():
            for word in ("planted", "answer", "look-alike", "E01", "error"):
                self.assertNotIn(word, text.lower() if word.islower() else text)


class TestPlanting(unittest.TestCase):
    def test_every_error_is_real_and_every_lookalike_is_innocent(self):
        for level in ("easy", "hard"):
            for seed in range(1, 9):
                batch = plant_errors.build_batch(seed, level)
                for rid, text in batch["reports"].items():
                    entry = batch["key"]["reports"][rid]
                    parsed = parse(text)
                    all_refs = set(parsed["rows"]) | set(parsed["sentences"])
                    error_refs, look_refs = set(), set()
                    for e in entry["errors"]:
                        self.assertTrue(set(e["refs"]) <= all_refs, e)
                        error_refs |= set(e["refs"])
                    for la in entry["lookalikes"]:
                        self.assertTrue(set(la["refs"]) <= all_refs, la)
                        look_refs |= set(la["refs"])
                    self.assertFalse(error_refs & look_refs, f"{level} {seed} {rid}")
                    if not entry["errors"]:   # a clean report (look-alikes included) breaks no identity
                        self.assertEqual(accounting.violations(accounting.cells_from_parsed(parsed)), [])

    def test_error_counts_per_level(self):
        easy = plant_errors.build_batch(2, "easy")["key"]["reports"].values()
        hard = plant_errors.build_batch(2, "hard")["key"]["reports"].values()
        self.assertEqual(sum(len(r["errors"]) for r in easy), 4)
        self.assertEqual(sum(len(r["errors"]) for r in hard), 8)
        self.assertTrue(all(len(r["errors"]) <= 1 for r in easy))
        self.assertTrue(all(len(r["errors"]) <= 2 for r in hard))


# ---- the detectors ----------------------------------------------------------------

class TestRuleChecker(unittest.TestCase):
    def test_catches_every_easy_error_without_false_alarms(self):
        for seed in range(1, 6):
            batch = plant_errors.build_batch(seed, "easy")
            for rid, text in batch["reports"].items():
                s = score.score_report(rule_checker.detect(text)["findings"], batch["key"]["reports"][rid], text)
                self.assertEqual(s["n_caught"], s["n_errors"], f"{seed} {rid}")
                self.assertEqual(s["n_hallucinated"] + s["n_lookalike_alarms"], 0, f"{seed} {rid}")

    def test_says_nothing_about_a_clean_report(self):
        rng = random.Random(11)
        text = render(make_reports.build_report(make_reports.build_model(rng), rng, "easy"))
        self.assertEqual(rule_checker.detect(text)["findings"], [])


class TestCalculator(unittest.TestCase):
    def test_arithmetic(self):
        self.assertEqual(calculator.evaluate("1,234.5 - 700.1"), 534.4)
        self.assertEqual(calculator.evaluate("round((1234.5 / 1140.2 - 1) * 100, 1)"), 8.3)
        self.assertEqual(calculator.evaluate("sum([1.5, 2.5, -1])"), 3.0)

    def test_refuses_anything_that_is_not_arithmetic(self):
        for bad in ["__import__('os').system('dir')", "open('x')", "(1).real", "x + 1", "'a' * 3",
                    "9 ** 99", "1 / 0", "[1, 2]", "lambda: 1"]:
            with self.assertRaises(calculator.CalcError, msg=bad):
                calculator.evaluate(bad)

    def test_run_reports_each_result_and_errors(self):
        text, is_error = calculator.run(["1 + 2", "nonsense"])
        self.assertIn("1. 1 + 2 = 3", text)
        self.assertIn("2. nonsense -> error", text)
        self.assertFalse(is_error)
        self.assertTrue(calculator.run(["x"])[1])
        self.assertTrue(calculator.run([])[1])


class TestClaudeDetector(unittest.TestCase):
    REPORT = render(make_reports.build_report(make_reports.build_model(random.Random(1)), random.Random(1), "easy"))

    def test_reader_submits_in_one_turn(self):
        fake = FakeClaude([reply(thinking("Checking totals."), tool("t1", "submit_findings", findings=[FINDING]))])
        result = claude_detector.review(self.REPORT, fake, calculator_on=False, log=quiet)
        self.assertIsNone(result["error"])
        self.assertEqual(result["findings"][0]["refs"], ["IS-07"])
        self.assertEqual(result["turns"], 1)
        request = fake.requests[0]
        self.assertEqual([t["name"] for t in request["tools"]], ["submit_findings"])
        self.assertEqual(request["output_config"], {"effort": claude_detector.EFFORT})
        self.assertEqual(request["thinking"]["type"], "adaptive")
        self.assertEqual(request["fallbacks"], "default")
        self.assertNotIn("calculate", request["system"])
        self.assertIn("<report>", request["messages"][0]["content"])

    def test_calculator_loop_sends_results_back(self):
        fake = FakeClaude([
            reply(tool("c1", "calculate", expressions=["63.3 + 138.6 + 88.8", "2 +"])),
            reply(tool("s1", "submit_findings", findings=[])),
        ])
        result = claude_detector.review(self.REPORT, fake, calculator_on=True, log=quiet)
        self.assertEqual(result["findings"], [])
        self.assertEqual(result["turns"], 2)
        tool_result = fake.requests[1]["messages"][-1]["content"][0]
        self.assertEqual(tool_result["tool_use_id"], "c1")
        self.assertIn("= 290.7", tool_result["content"])
        self.assertIn("error", tool_result["content"])
        self.assertFalse(tool_result["is_error"])
        self.assertIn("cache_control", fake.requests[0])
        self.assertIn("calculate", [s["kind"] for s in result["steps"]])

    def test_calculator_is_refused_when_switched_off(self):
        fake = FakeClaude([reply(tool("c1", "calculate", expressions=["1+1"])),
                           reply(tool("s1", "submit_findings", findings=[]))])
        claude_detector.review(self.REPORT, fake, calculator_on=False, log=quiet)
        self.assertTrue(fake.requests[1]["messages"][-1]["content"][0]["is_error"])

    def test_reminds_once_then_gives_up(self):
        words = SimpleNamespace(type="text", text="Looks fine to me.")
        fake = FakeClaude([reply(words, stop_reason="end_turn"), reply(words, stop_reason="end_turn")])
        result = claude_detector.review(self.REPORT, fake, log=quiet)
        self.assertIn("without submitting", result["error"])
        self.assertEqual(fake.requests[1]["messages"][-1]["content"], "Please finish by calling submit_findings.")

    def test_refusal_and_cut_off_stop_safely(self):
        for stop, message in (("refusal", "declined"), ("max_tokens", "cut off")):
            result = claude_detector.review(self.REPORT, FakeClaude([reply(stop_reason=stop)]), log=quiet)
            self.assertIn(message, result["error"])
            self.assertEqual(result["findings"], [])

    def test_models_without_fallbacks_get_none(self):
        fake = FakeClaude([reply(tool("s1", "submit_findings", findings=[]))])
        claude_detector.review(self.REPORT, fake, model="claude-haiku-5-5", log=quiet)
        self.assertNotIn("fallbacks", fake.requests[0])

    def test_malformed_findings_are_cleaned(self):
        raw = {"findings": [{"refs": ["is-07 "], "error_type": "made_up", "explanation": "x",
                             "values_cited": [{"ref": "IS-07", "value": "oops"}]}, "junk"]}
        cleaned = claude_detector.clean_findings(raw)
        self.assertEqual(cleaned, [{"refs": ["IS-07"], "error_type": "other", "explanation": "x", "values_cited": []}])

    def test_cost(self):
        totals = {"input": 1_000_000, "output": 100_000, "cache_write": 0, "cache_read": 1_000_000}
        self.assertAlmostEqual(claude_detector.cost_usd(totals, "claude-opus-5-5"), 4.0 + 2.0 + 0.2)


class TestDetectorsNeverSeeTheKey(unittest.TestCase):
    def test_detector_code_does_not_open_the_key(self):
        for name in ("rule_checker.py", "claude_detector.py", "calculator.py", "report_format.py", "accounting.py"):
            source = (ROOT / name).read_text(encoding="utf-8")
            self.assertNotIn("answer_key", source, name)
            self.assertNotIn("true_values", source, name)

    def test_load_reports_reads_only_the_reports_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            plant_errors.write_batch(plant_errors.build_batch(1, "easy", 3), tmp)
            self.assertEqual(sorted(plant_errors.load_reports(tmp)), ["R01", "R02", "R03"])
            self.assertTrue((Path(tmp) / "key" / "answer_key.json").exists())


# ---- scoring ----------------------------------------------------------------------

class TestScore(unittest.TestCase):
    KEY = {"errors": [{"id": "E01", "type": "total_mismatch", "refs": ["IS-07", "IS-08"]},
                      {"id": "E02", "type": "commentary_contradiction", "refs": ["MC-2"]}],
           "lookalikes": [{"id": "L01", "kind": "non_gaap", "refs": ["MC-5", "NT-2"]}]}
    TEXT = ("Report R01 | x\n| IS-07 | Total operating expenses | 300.0 | 246.6 |\n"
            "- [MC-2] Revenue increased 9.8% to $2,114.0 million.\n")

    def f(self, refs, kind="total_mismatch", cited=()):
        return {"refs": refs, "error_type": kind, "explanation": "", "values_cited": list(cited)}

    def test_outcomes(self):
        findings = [self.f(["IS-07"], cited=[{"ref": "IS-07", "value": 300.0}, {"ref": "IS-07", "value": 310.0}]),
                    self.f(["IS-08"], "other"),
                    self.f(["NT-2"], "other"),
                    self.f(["BS-99"], "other", cited=[{"ref": "BS-99", "value": 1.0}])]
        s = score.score_report(findings, self.KEY, self.TEXT)
        self.assertEqual([o["outcome"] for o in s["outcomes"]], ["caught", "duplicate", "lookalike", "hallucinated"])
        self.assertEqual((s["n_caught"], s["n_type_correct"], s["n_correct"]), (1, 1, 2))
        self.assertEqual(s["missed"], ["E02"])
        self.assertEqual((s["values_cited"], s["values_misquoted"]), (3, 2))
        self.assertEqual(s["n_lookalikes_flagged"], 1)

    def test_values_in_sentences_and_negatives(self):
        parsed = parse(self.TEXT + "| CF-03 | Change in accounts receivable | (21.2) | (11.0) |\n")
        self.assertTrue(score.value_in_report("MC-2", 9.8, parsed))
        self.assertTrue(score.value_in_report("CF-03", -21.2, parsed))
        self.assertTrue(score.value_in_report("cf-03", 21.2, parsed))
        self.assertFalse(score.value_in_report("MC-2", 12.0, parsed))

    def test_aggregate(self):
        caught = {"result": {"cost_usd": 0.1}, "score": score.score_report([self.f(["MC-2"], "commentary_contradiction")], self.KEY, self.TEXT)}
        clean = {"result": {"cost_usd": 0.3}, "score": score.score_report([self.f(["IS-01"])], {"errors": [], "lookalikes": []}, self.TEXT)}
        m = score.aggregate([caught, clean])
        self.assertEqual((m["recall"], m["precision"], m["clean_report_alarm_rate"]), (0.5, 0.5, 1.0))
        self.assertAlmostEqual(m["cost_per_report"], 0.2)


# ---- the whole pipeline -----------------------------------------------------------

class TestExperiments(unittest.TestCase):
    def test_free_and_fake_paid_runs_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            fake_replies = [reply(tool(f"s{i}", "submit_findings", findings=[])) for i in range(20)]
            with mock.patch.object(experiments, "RESULTS_DIR", tmp / "results"), \
                    mock.patch.object(experiments, "batch_dir", lambda level, seed: tmp / "data" / level / str(seed)), \
                    mock.patch.object(claude_detector, "make_client", lambda: FakeClaude(fake_replies)):
                args = Namespace(detectors=["rules", "claude"], levels=["easy"], seeds=2, first_seed=1, reports=3,
                                 model="claude-opus-5-5", effort="medium", tag="test", yes=True)
                experiments.run(args)
                data = json.loads((tmp / "results" / "test.json").read_text(encoding="utf-8"))
                self.assertEqual(len(data["records"]), 12)
                summary = (tmp / "results" / "summary.md").read_text(encoding="utf-8")
                self.assertIn("| easy | rules |", summary)
                self.assertIn("| easy | claude |", summary)

    def test_paid_run_needs_yes(self):
        with mock.patch.object(claude_detector, "make_client", side_effect=AssertionError("must not connect")):
            args = Namespace(detectors=["claude"], levels=["easy"], seeds=1, first_seed=1, reports=2,
                             model="claude-opus-5-5", effort="medium", tag="never", yes=False)
            experiments.run(args)


class TestDemo(unittest.TestCase):
    def test_app_runs_without_errors_and_without_the_api(self):
        from streamlit.testing.v1 import AppTest
        with mock.patch.dict(sys.modules, {"anthropic": None}):   # importing it would fail
            app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120).run()
        self.assertFalse(app.exception, app.exception)


if __name__ == "__main__":
    unittest.main()
