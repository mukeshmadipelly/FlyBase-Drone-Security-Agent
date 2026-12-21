from unittest import TestCase
from garden import paired_inputs, rule_check


class AssessmentTests(TestCase):
    def test_smoke_overrides_an_expected_visit_even_after_camera_moves(self):
        from garden import rules_result
        case = paired_inputs()[0]
        case["frames"][1].update(object="smoke", zone="Firewood stand")
        self.assertTrue(rule_check(case)[0])
        result = rules_result(case)
        self.assertTrue(result.alert)
        self.assertEqual(result.severity, "high")
        self.assertIn("C02", result.evidence)

    def test_evaluation_repeats_call_provider_and_count_failed_calls(self):
        from garden import run_evaluation, assess
        case = paired_inputs()[0]
        saved = assess(case, None)[0].model_dump()
        replies = iter([saved, {"wrong": "shape"}, None])

        def provider(case, key):
            response = next(replies)
            if response is None:
                raise TimeoutError
            return response

        report = run_evaluation([case, case, case], "test", request=provider)
        self.assertEqual(report["failures"], 2)
        self.assertEqual([r["source"] for r in report["runs"]], ["live", "failed", "failed"])
        self.assertIsNone(report["runs"][1]["result"])

    def test_rules_alone_never_calls_ai_and_uses_same_inputs(self):
        from garden import run_evaluation
        cases = paired_inputs()
        def forbidden(*args):
            self.fail("Provider was called during rules-only comparison")
        baseline = run_evaluation(cases, None, forbidden, rules_only=True)
        hybrid = run_evaluation(cases, None)
        self.assertEqual(hybrid["failures"], 2)
        for a, b in zip(baseline["runs"], hybrid["runs"]):
            self.assertEqual(a["input"], b["input"])
            self.assertEqual(a["result"], b["rules"])
        self.assertEqual([r["result"].alert for r in baseline["runs"]], [False, True])

    def test_evaluation_preserves_mandatory_alert_when_model_disagrees(self):
        from garden import run_evaluation, assess
        case = paired_inputs()[0]
        response = assess(case, None)[0].model_dump()
        case["frames"][1]["object"] = "fire"
        outcome = run_evaluation([case], "test", lambda *_: response)["runs"][0]
        self.assertFalse(outcome["ai"].alert)
        self.assertTrue(outcome["result"].alert)
        self.assertEqual(outcome["result"].severity, "high")

    def test_simulated_followup_is_once_per_open_incident(self):
        from incidents import Incident, load_scenario
        for outcome in ("Accepted", "Rejected"):
            case = load_scenario("Garage")
            incident = Incident(case["profile"])
            for frame in case["frames"]:
                incident.observe(frame)
            self.assertEqual(incident.alert.severity, "medium")
            self.assertIsNone(incident.request)
            incident.reinspect(outcome)
            original = incident.request.copy()
            incident.reinspect("Accepted")
            self.assertEqual(incident.request, original)
            self.assertEqual(incident.request["zone"], "Garage")
            self.assertEqual(incident.request["status"], outcome)
            self.assertFalse(incident.resolved)
            if outcome == "Accepted":
                self.assertIsNone(incident.frames[-1]["object"])
                self.assertEqual(incident.frames[-1]["source"], "Simulated reinspection")
            else:
                self.assertIn("human check", incident.request["recommendation"])
                self.assertEqual(len(incident.frames), len(case["frames"]))
            incident.resolve_by_human()
            self.assertTrue(incident.resolved)

    def test_smoke_alert_precedes_followup_and_updates_one_incident(self):
        from incidents import Incident, load_scenario
        case = load_scenario("Smoke")
        incident = Incident(case["profile"])
        first, smoke, again, gap = case["frames"]
        incident.observe(first)
        self.assertIsNone(incident.alert)
        incident.observe(smoke)
        self.assertEqual(incident.alert.severity, "high")
        self.assertIsNone(incident.request)
        incident.observe(again)
        incident.observe(gap)
        incident.reinspect("Accepted")
        self.assertEqual(incident.alert.evidence, ["S02", "S03"])
        self.assertFalse(incident.resolved)

    def test_demo_cache_labels_differ_from_evaluation(self):
        from garden_view import demo_assessment
        from garden import assess
        from unittest.mock import patch, Mock
        case = paired_inputs()[0]
        response = assess(case, None)[0]
        with patch("garden.OpenAI") as client:
            provider = client.return_value.__enter__.return_value.chat.completions.create
            msg = Mock(content=response.model_dump_json())
            provider.return_value.choices = [Mock(message=msg, finish_reason="stop")]
            case["profile"]["visitor"] = "test cache"
            self.assertEqual(demo_assessment(case, "test")[1], "live")
            self.assertEqual(demo_assessment(case, "test")[1], "cached")
            self.assertEqual(demo_assessment(paired_inputs()[0], None)[1], "recorded")

    def test_rules_only_view_and_exact_history_difference(self):
        from streamlit.testing.v1 import AppTest
        from unittest.mock import patch
        from pathlib import Path
        ui = AppTest.from_file(str(Path(__file__).with_name("app.py")), default_timeout=30).run()
        with patch("streamlit.secrets", {}):
            ui.segmented_control[0].set_value("Garden history").run()
        ui.radio(key="mode").set_value("Rules only").run()
        self.assertFalse(ui.exception)
        self.assertEqual(sum("Live · Rules only" in c.value for c in ui.caption), 2)
        self.assertTrue(any("Identical" in m.value for m in ui.markdown))
        self.assertEqual(ui.table[0].value["Changed field"].tolist(), ["Frame ID", "Zone", "Action"])

    def test_public_incident_replays_and_manual_resolution(self):
        from streamlit.testing.v1 import AppTest
        from pathlib import Path
        from unittest.mock import patch
        with patch("streamlit.secrets", {}):
            ui = AppTest.from_file(str(Path(__file__).with_name("app.py")), default_timeout=30).run()
            ui.segmented_control[0].set_value("Smoke safety").run()
            self.assertFalse(ui.exception)
            self.assertIn("High severity", ui.error[0].value)
            self.assertIn("S02", ui.error[0].value)
            self.assertTrue(any("Accepted" in item.value for item in ui.success))
            self.assertIn("S02-R", ui.dataframe[0].value["Frame"].tolist())
            ui.radio(key="outcome").set_value("Rejected").run()
            self.assertTrue(any("Drone busy" in item.value for item in ui.warning))
            self.assertNotIn("S02-R", ui.dataframe[0].value["Frame"].tolist())
            next(b for b in ui.button if b.label == "Resolve as homeowner").click().run()
            self.assertTrue(any("Resolved by homeowner" in m.value for m in ui.markdown))
            ui.segmented_control[0].set_value("Reinspection").run()
            self.assertTrue(any("Open" in m.value for m in ui.markdown))

    def test_matching_recorded_review_exists_for_each_public_replay(self):
        from incidents import load_scenario
        from garden import assess
        for case in [*paired_inputs(), load_scenario("Garage"), load_scenario("Smoke")]:
            result, reason = assess(case, None)
            self.assertTrue(reason)
            self.assertIsNotNone(result)
            self.assertEqual(set(result.evidence), {f["id"] for f in case["frames"]})

    def test_pair_comparison_rejects_current_frame_or_profile_changes(self):
        from garden_view import compare_inputs
        from copy import deepcopy
        for change in ("battery", "occupancy"):
            gate, fence = paired_inputs()
            fence = deepcopy(fence)
            if change == "battery":
                fence["frames"][-1]["battery"] -= 1
            else:
                fence["profile"]["occupancy"] = "unknown"
            with self.assertRaises(ValueError):
                compare_inputs([gate, fence])

    def test_failed_fresh_evaluation_shows_no_substitute_verdict(self):
        from pathlib import Path
        from streamlit.testing.v1 import AppTest
        from unittest.mock import patch
        with patch("streamlit.secrets", {"EXPLABS_API_KEY": "test"}), patch("garden.OpenAI") as client:
            provider = client.return_value.__enter__.return_value.chat.completions.create
            provider.side_effect = TimeoutError
            ui = AppTest.from_file(str(Path(__file__).with_name("app.py")), default_timeout=30).run()
            ui.segmented_control[0].set_value("Garden history").run()
            self.assertEqual(len(ui.info), 2)
            next(b for b in ui.button if b.label == "Run fresh evaluation").click().run()
            self.assertFalse(ui.exception)
            self.assertTrue(any("2 failures" in m.value for m in ui.markdown))
            self.assertFalse(ui.info)
            self.assertEqual(sum("Failed" in m.value for m in ui.warning), 2)
            self.assertFalse(any("**Observed**" in m.value for m in ui.markdown))
