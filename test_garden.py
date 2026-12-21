from copy import deepcopy
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

import httpx
from openai import APITimeoutError, RateLimitError
from streamlit.testing.v1 import AppTest

from garden import MODEL, assess, observations, paired_inputs, rule_check, validate_result


class GardenTests(TestCase):
    def setUp(self):
        self.gate, self.fence = paired_inputs()

    def test_only_earlier_history_changes(self):
        self.assertEqual(self.gate["profile"], self.fence["profile"])
        self.assertEqual(self.gate["frames"][1:], self.fence["frames"][1:])
        self.assertNotEqual(self.gate["frames"][0]["action"], self.fence["frames"][0]["action"])
        self.assertEqual(rule_check(self.gate), (True, []))
        self.assertEqual(rule_check(self.fence), (True, [("H01", "Boundary climbing")]))
        for case in (self.gate, self.fence):
            for frame in observations(case)["frames"]:
                self.assertNotIn("text", frame)
                self.assertNotIn("label", frame)

    def test_scoped_and_expiring_permissions(self):
        self.gate["profile"]["until"] = self.gate["frames"][-1]["time"]
        self.assertFalse(rule_check(self.gate)[0])
        self.fence["frames"][-1]["zone"] = "Garage"
        self.assertEqual(rule_check(self.fence), (False, [("H01", "Boundary climbing"),
                                                         ("C03", "Restricted zone")]))

    def test_access_rules_use_observed_actions_and_scope_at_time_of_entry(self):
        from garden import rules_result
        approach = self.gate["frames"][0]
        approach.update(zone="Side wall", action="climb_fence", id="X5")
        result = rules_result(self.gate)
        self.assertEqual((result.label, result.severity, result.evidence), ("suspicious", "medium", ["X5"]))
        approach.update(action="standing beside fence")
        self.assertFalse(rules_result(self.gate).alert)
        approach.update(action="enter")
        self.assertTrue(rules_result(self.gate).alert)
        approach.update(zone="Main gate")
        self.assertFalse(rules_result(self.gate).alert)
        self.gate["profile"]["from"] = self.gate["frames"][-1]["time"]
        self.assertTrue(rules_result(self.gate).alert)
        approach.update(action="force_door")
        self.gate["profile"]["occupancy"] = "home"
        self.assertTrue(rules_result(self.gate).alert)

    def test_same_gate_timer_in_baseline(self):
        from garden import rules_result
        from patrol import read_frames
        self.gate["frames"] = read_frames()[6:]
        self.assertEqual(rules_result(self.gate).evidence, ["F07", "F08", "F09", "F10", "F11"])
        self.gate["frames"][2].pop("continuous_from")
        self.assertFalse(rules_result(self.gate).alert)

    def test_recorded_review_uses_the_matching_evidence(self):
        for case, expected in ((self.gate, False), (self.fence, True)):
            result, reason = assess(case, None)
            self.assertTrue(reason)
            self.assertEqual(result.alert, expected)
            self.assertEqual(result.evidence, [row["id"] for row in case["frames"]])

    def test_foreign_missing_duplicate_or_unlisted_citation_rejected(self):
        saved = assess(self.gate, None)[0].model_dump()
        for ids in (["H01", "C02", "C03"], [], ["G01", "C02", "C02"], ["G01", "C02", "C03", "ZZ99"]):
            with self.assertRaises(ValueError):
                validate_result(self.gate, dict(saved, evidence=ids))
        with self.assertRaises(ValueError):
            validate_result(self.gate, dict(saved, inference="From H01, a visitor entered."))

    def test_failed_requests_replay_only_matching_recordings(self):
        request = httpx.Request("POST", "https://example.invalid")
        errors = [RateLimitError("limit", response=httpx.Response(429, request=request), body=None),
                  APITimeoutError(request=request), ValueError("malformed JSON")]
        for error in errors:
            result, reason = assess(self.fence, "test", Mock(side_effect=error))
            self.assertTrue(reason)
            self.assertTrue(result.alert)
        changed = deepcopy(self.fence)
        changed["frames"][0]["action"] = "stands beside the fence"
        self.assertIsNone(assess(changed, None)[0])

    def test_wrong_model_evidence_uses_flagged_fallback(self):
        other_case = assess(self.gate, None)[0].model_dump()
        review, reason = assess(self.fence, "test", Mock(return_value=other_case))
        self.assertIn("validation", reason)
        self.assertTrue(review.alert)

    def test_expected_route_does_not_prove_permission(self):
        output = assess(self.fence, None)[0].model_dump()
        output["inference"] = "A fence crossing was unauthorized."
        result, reason = assess(self.fence, "test", Mock(return_value=output))
        self.assertEqual(reason, "Unsupported permission claim")
        self.assertNotEqual(result.inference, output["inference"])

    def test_live_path_does_not_force_expected_alert(self):
        output = assess(self.fence, None)[0].model_dump()
        output.update(alert=False, severity="none", label="unexpected")
        result, reason = assess(self.fence, "test", Mock(return_value=output))
        self.assertIsNone(reason)
        self.assertFalse(result.alert)

    def test_sdk_request_uses_only_structured_facts(self):
        import json
        with patch("garden.OpenAI") as client:
            fake = client.return_value.__enter__.return_value.chat.completions.create
            output = assess(self.fence, None)[0].model_dump()
            msg = Mock(content=json.dumps(output))
            fake.return_value.choices = [Mock(message=msg)]
            result, reason = assess(self.fence, "test")
            self.assertTrue(result.alert)
            self.assertIsNone(reason)
            self.assertEqual(fake.call_args.kwargs["model"], MODEL)
            sent = json.loads(fake.call_args.kwargs["messages"][1]["content"])
            self.assertEqual(sent, observations(self.fence))
            schema = fake.call_args.kwargs["response_format"]["json_schema"]["schema"]
            self.assertEqual(schema["properties"]["evidence"]["items"]["enum"], ["H01","C02","C03"])

    def test_bad_provider_response_never_exposes_payload(self):
        with patch("garden.OpenAI") as client:
            create = client.return_value.__enter__.return_value.chat.completions.create
            for finish, content, expected in (
                    ("length", "", "Model response truncated"),
                    ("stop", None, "Empty model response"),
                    ("stop", "private response", "Invalid JSON response"),
                    ("stop", '{"wrong":"private response"}', "Response schema failed validation")):
                create.return_value.choices = [Mock(finish_reason=finish, message=Mock(content=content))]
                result, reason = assess(self.fence, "test")
                self.assertEqual(reason, expected)
                self.assertTrue(result.alert)

    def test_safety_rule_visible_even_if_ai_returns_no_alert(self):
        from garden_view import show_history
        result, _ = assess(self.gate, None)
        self.gate["frames"][1]["object"] = "smoke"
        with patch("garden_view.demo_assessment", return_value=(result, "live", "now")), patch("garden_view.st") as ui:
            show_history(self.gate, True)
            ui.error.assert_called_once_with("Rule alert · High severity")

    def test_streamlit_navigation_and_fallback(self):
        with patch("streamlit.secrets", {}):
            app = AppTest.from_file(str(Path(__file__).with_name("app.py")), default_timeout=30).run()
            app.segmented_control[0].set_value("Garden history").run()
            self.assertFalse(app.exception)
            self.assertEqual(sum("Recorded fallback · gpt-6-luna" in i.value for i in app.info), 2)
            self.assertIn("Rule alert · Medium severity", app.error[0].value)
            self.assertTrue(any("Boundary climbing" in m.value for m in app.markdown))
            self.assertFalse(any("AI-raised alert" in w.value for w in app.warning))
            self.assertEqual(len(app.success), 1)
            app.segmented_control[0].set_value("Midnight gate").run()
            self.assertFalse(app.exception)
            self.assertIn("00:00:00", app.warning[0].value)
