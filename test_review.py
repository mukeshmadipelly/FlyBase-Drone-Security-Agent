import base64
from io import BytesIO
import json
from unittest import TestCase
from unittest.mock import patch

from PIL import Image
from streamlit.testing.v1 import AppTest

from garden import ROOT, validate_result
from review import analyze, answer, digest, library, query, read_samples


def jpeg(size=80):
    buf = BytesIO()
    Image.new("RGB", (size, 40), "blue").save(buf, "JPEG")
    return base64.b64encode(buf.getvalue()).decode()


class DeskTests(TestCase):
    def test_all_public_frames_and_recordings(self):
        saved = json.loads((ROOT / "briefings.json").read_text(encoding="utf-8"))
        for name, case in library().items():
            rows = case["frames"]
            ids = {f["id"] for f in rows}
            self.assertEqual(query(rows, None, rows[0]["time"], rows[-1]["time"]), rows)
            record = saved[digest(case)]
            for kind in ("summary", "followup"):
                self.assertTrue(record[kind]["text"])
                self.assertTrue(set(record[kind]["evidence"]) <= ids)
                self.assertTrue(record[kind]["evidence"])
            if name in ("Unusual visitor", "Driveway review"):
                validate_result(case, record["assessment"])

    def test_search_time_range_crossing_midnight_and_object(self):
        rows = library()["Midnight gate"]["frames"]
        self.assertEqual([r["id"] for r in query(rows,"person",rows[9]["time"], rows[10]["time"])],
                         ["F10", "F11"])
        self.assertEqual(len(query(rows,"truck",rows[0]["time"], rows[-1]["time"])), 4)
        self.assertFalse(query(rows, None, rows[-1]["time"], rows[0]["time"]))

    def test_followup_scoped_to_selected_patrol(self):
        case = library()["Driveway review"]
        with patch("review.completion",return_value={"text":"No.", "evidence":["F02"]}) as call:
            with self.assertRaises(ValueError):
                answer(case, "test", "Did a door open?")
            call.return_value["evidence"] = ["D01","D03"]
            self.assertEqual(answer(case,"test","Did it open?",[{"question":"Which car?"}])["text"],"No.")
            data = json.loads(call.call_args.args[2])
            self.assertEqual(data["previous"], [{"question":"Which car?"}])
            self.assertNotIn("expected",data)
            self.assertNotIn("text",data["patrol"]["frames"][0])

    def test_private_samples_validation(self):
        frame = {"ms":500, "jpeg":jpeg()}
        for bad in ([],[frame]*11,[frame,frame],[dict(frame,ms=130000)],[dict(frame,jpeg="!bad")],
                    [dict(frame,jpeg=jpeg(769))], [dict(frame,jpeg="A"*400001)]):
            with self.assertRaises(ValueError):
                read_samples(bad)
        self.assertEqual(read_samples([frame])[0][:2], ("V01","00:00.500"))

    def test_video_citations_and_multiobject_search(self):
        samples = read_samples([{"ms":n,"jpeg":jpeg()} for n in (50,3050,5050)])
        result = {"summary":"Smoke is visible.", "frames":[
            {"id":"V01","description":"A car is visible.","objects":["car"],"access":"none"},
            {"id":"V02","description":"A person climbs a fence.","objects":["person"],"access":"climbing perimeter"},
            {"id":"V03","description":"Smoke beside a car.","objects":["car","smoke"],"access":"none"}]}
        with patch("review.completion", return_value=result) as call:
            case, summary = analyze(samples,"test")
            self.assertEqual(summary,"Smoke is visible.")
            self.assertEqual([f["severity"] for f in case["frames"]],[None,"medium","high"])
            self.assertEqual(len(query(case["frames"],"car","00:00.050","00:05.050")),2)
            self.assertTrue(call.call_args.args[2][1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))
            result["frames"][1]["id"] = "unknown"
            with self.assertRaises(ValueError):
                analyze(samples,"test")

    def test_offline_ui_no_cross_patrol_history(self):
        with patch("streamlit.secrets", {}):
            app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=35).run()
            app.segmented_control[0].set_value("Patrol review").run()
            self.assertFalse(app.exception)
            self.assertEqual(len(app.dataframe[0].value), 12)
            next(b for b in app.button if b.label=="What next?").click().run()
            self.assertTrue(any("Clear conversation" == b.label for b in app.button))
            app.selectbox(key="desk_history").set_value("Unusual visitor").run()
            self.assertFalse(app.exception)
            self.assertFalse(any("Clear conversation" == b.label for b in app.button))
            self.assertEqual(len(app.dataframe[0].value), 2)
            app.selectbox(key="desk_history").set_value("Garden · Open gate").run()
            app.multiselect[0].set_value(["Garden"])
            next(b for b in app.button if b.label=="Check changed profile").click().run()
            self.assertFalse(app.exception)
            self.assertTrue(any("Restricted zone" in w.value for w in app.warning))
            self.assertNotIn("Garden",library()["Garden · Open gate"]["profile"]["restricted_zones"])
            app.segmented_control[0].set_value("Video").run()
            self.assertFalse(app.exception)
