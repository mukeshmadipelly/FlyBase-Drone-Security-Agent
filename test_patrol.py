from copy import deepcopy
from datetime import datetime, timedelta
from unittest import TestCase
from patrol import first_alert, index_patrol, read_frames, search


class GatePatrolTests(TestCase):
    def setUp(self):
        self.frames = read_frames()
        self.db = index_patrol(self.frames)
        self.addCleanup(self.db.close)
        self.rows = search(self.db)

    def replay(self, frames):
        db = index_patrol(frames)
        self.addCleanup(db.close)
        return search(db)

    def test_truck_logged_correctly(self):
        trucks = search(self.db, "pickup")
        self.assertEqual([r["id"] for r in trucks], ["F01", "F02", "F03", "F04"])
        self.assertEqual([r["entries"] for r in trucks], [1, 1, 1, 2])
        self.assertEqual(trucks[0]["zone"], "Main gate")
        self.assertEqual(trucks[0]["time"][11:19], "23:54:00")
        self.assertEqual(trucks[0]["color"], "blue")
        self.assertEqual(trucks[0]["event"], "Truck entry 1")

    def test_alert_at_midnight(self):
        self.assertIsNone(first_alert(self.rows[:10], 120))
        alert = first_alert(self.rows, 120)
        self.assertEqual(alert["time"], "2026-12-21T00:00:00+05:30")
        self.assertEqual(alert["evidence"], ["F07", "F08", "F09", "F10", "F11"])

    def test_threshold_recalculation(self):
        self.assertEqual(first_alert(self.rows, 60)["id"], "F09")
        self.assertEqual(first_alert(self.rows, 150)["id"], "F12")
        self.assertIsNone(first_alert(self.rows, 180))
        with self.assertRaises(ValueError):
            first_alert(self.rows, 0)

    def test_inclusive_range_spans_midnight(self):
        args = (self.frames[9]["time"], self.frames[10]["time"])
        self.assertEqual([f["id"] for f in search(self.db, "person", *args)], ["F10", "F11"])
        self.assertFalse(search(self.db, "truck", *args))
        self.assertEqual(len(self.rows), 12)
        self.assertIsNone(self.rows[5]["object"])

    def test_gap_resets_timer(self):
        self.assertEqual(self.rows[6]["seconds"], 0)
        for change in (dict(zone="Garden"), dict(track="other"), dict(continuous_from=None),
                       dict(object=None)):
            frames = deepcopy(self.frames)
            frames[8].update(change)
            self.assertIsNone(first_alert(self.replay(frames), 120), change)

    def test_missing_frame_even_with_stale_continuity(self):
        del self.frames[8]
        self.frames[8]["continuous_from"] = "F08"
        self.assertIsNone(first_alert(self.replay(self.frames), 120))

    def test_daytime_and_captions(self):
        for frame in self.frames:
            frame["text"] = "This caption should not influence any rule."
        self.assertEqual(first_alert(self.replay(self.frames), 120)["id"], "F11")
        for frame in self.frames:
            frame["time"] = (datetime.fromisoformat(frame["time"]) + timedelta(hours=10)).isoformat()
        self.assertIsNone(first_alert(self.replay(self.frames), 120))

    def test_reject_bad_input(self):
        with self.assertRaises(ValueError):
            index_patrol(self.frames[::-1])
        with self.assertRaises(ValueError):
            index_patrol([dict(self.frames[0], battery=-1)])
