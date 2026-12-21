from contextlib import redirect_stdout
import csv
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from openai.types.chat import ChatCompletion
import httpx
from openai import RateLimitError

from garden import MODEL, ROOT, rules_result


def answer(content):
    return ChatCompletion.model_validate({
        "id": "reply", "created": 0, "object": "chat.completion", "model": MODEL,
        "choices": [{"index": 0, "finish_reason": "stop",
                     "message": {"role": "assistant", "content": content}}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}
    })


class EvaluationTests(TestCase):
    def setUp(self):
        self.example = json.loads((ROOT / "dummy.json").read_text())[0]
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.out = Path(self.folder.name) / "new"
        self.path = Path(self.folder.name) / "sample.json"

    def run_batch(self, replies):
        from evaluate import main
        self.path.write_text(json.dumps([self.example]))
        with patch("evaluate.sleep"), patch.dict("os.environ", EXPLABS_API_KEY="test"), patch("garden.OpenAI") as client, \
                patch("evaluate.rules_result", wraps=rules_result) as rules, redirect_stdout(io.StringIO()):
            create = client.return_value.__enter__.return_value.chat.completions.create
            create.side_effect = replies
            exit_code = main([str(self.path), "--out", str(self.out), "--usd-per-million", "2", "5"])
            self.assertEqual(rules.call_count, 1)
            self.assertEqual(create.call_count, 5)
            for call in create.call_args_list:
                sent = json.loads(call.kwargs["messages"][1]["content"])
                self.assertEqual(sent, {"profile": self.example["profile"],
                                       "frames": [{k: v for k, v in f.items() if k != "text"}
                                                  for f in self.example["frames"]]})
        return exit_code

    def test_one_baseline_five_attempts_no_answers_or_replacement_verdicts(self):
        base = rules_result(self.example).model_dump()
        raised = dict(base, alert=True, label="suspicious", severity="medium")
        self.assertEqual(self.run_batch([answer(json.dumps(base)), answer(json.dumps(raised)),
                                         answer("invalid"), TimeoutError(), answer("{}")]), 1)
        rows = [json.loads(line) for line in (self.out / "responses.jsonl").read_text().splitlines()]
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows[3]["response"]["choices"][0]["message"]["content"], "invalid")
        self.assertIsNone(rows[4]["result"])
        with (self.out / "review.csv").open(encoding="utf-8-sig", newline="") as handle:
            review = list(csv.DictReader(handle))
        self.assertEqual(len(review), 6)
        self.assertTrue(all(r["unsupported_claims"] == "" for r in review))
        report = json.loads((self.out / "summary.json").read_text())
        self.assertEqual(report["rules"]["correct_labels"], 1)
        summary = report["hybrid"]
        self.assertEqual(summary["failures"], 3)
        self.assertEqual(summary["correct_labels"], 1)
        self.assertEqual(summary["false_alerts"], 1)
        self.assertEqual(summary["ai_only_false_alerts"], 1)
        self.assertEqual(summary["disagreements"], 1)
        self.assertEqual(summary["unknown_costs"], 1)
        self.assertAlmostEqual(summary["known_usd"], 0.0012)
        self.assertIsNone(summary["total_usd"])
        self.assertTrue(report["cases"][0]["label_changed"])

    def test_provider_cost_and_http_failures_are_retained_without_credentials(self):
        reply = answer(rules_result(self.example).model_dump_json())
        reply.usage.cost = 0.004
        self.example["expected"]["alert"] = True
        error = RateLimitError("limit", response=httpx.Response(
            429, request=httpx.Request("POST", "https://example.invalid"),
            json={"error": "quota for test"}), body=None)
        self.assertEqual(self.run_batch([reply] * 4 + [error]), 1)
        log = (self.out / "responses.jsonl").read_text()
        self.assertNotIn("quota for test", log)
        self.assertEqual(json.loads(log.splitlines()[-1])["response"]["http_status"], 429)
        report = json.loads((self.out / "summary.json").read_text())
        self.assertEqual(report["hybrid"]["missed_alerts"], 4)
        self.assertEqual(report["hybrid"]["known_usd"], 0.016)
        self.assertEqual(report["rules"]["missed_alerts"], 1)

    def test_hybrid_keeps_floor_and_reports_raw_model_disagreement(self):
        reply = answer(rules_result(self.example).model_dump_json())
        self.example["frames"][0]["object"] = "fire"
        self.example["expected"].update(label="suspicious", alert=True)
        self.assertEqual(self.run_batch([reply] * 5), 0)
        report = json.loads((self.out / "summary.json").read_text())["hybrid"]
        self.assertEqual(report["raw_disagreements"], 5)
        self.assertEqual(report["disagreements"], 0)
        self.assertEqual(report["missed_alerts"], 0)
        self.assertEqual(report["correct_labels"], 5)

    def test_reject_leaked_fields_and_invalid_second_case_before_any_request(self):
        from evaluate import main
        from contextlib import redirect_stderr
        first = json.loads(json.dumps(dict(self.example, id="first")))
        for section in (self.example["profile"], self.example["frames"][0]):
            section["label"] = "unexpected"
            self.path.write_text(json.dumps([first, self.example]))
            with patch("garden.OpenAI") as client, redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                main([str(self.path), "--out", str(self.out)])
            client.assert_not_called()
            self.assertFalse(self.out.exists())
            del section["label"]
