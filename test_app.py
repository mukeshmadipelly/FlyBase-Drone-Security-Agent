from pathlib import Path
from unittest import TestCase

from streamlit.testing.v1 import AppTest


class GatewatchUITests(TestCase):
    def setUp(self):
        self.ui = AppTest.from_file(str(Path(__file__).with_name("app.py")), default_timeout=35).run()
        self.assertFalse(self.ui.exception)

    def test_threshold_and_evidence(self):
        ui = self.ui
        self.assertIn("00:00:00", ui.warning[0].value)
        ui.selectbox(key="threshold").set_value(180).run()
        self.assertFalse(ui.warning)
        self.assertIn("No alert", ui.info[0].value)
        ui.selectbox(key="threshold").set_value(60).run()
        self.assertIn("23:59:00", ui.warning[0].value)
        next(b for b in ui.button if b.label == "F07").click().run()
        self.assertFalse(ui.warning)
        self.assertEqual(len(ui.dataframe[0].value), 7)

    def test_gap_and_stepping(self):
        ui = self.ui
        ui.slider(key="cursor").set_value(6).run()
        self.assertIn("Coverage gap", ui.info[0].value)
        next(b for b in ui.button if b.label == "Next").click().run()
        self.assertIn("No alert", ui.info[0].value)
        self.assertEqual(ui.dataframe[0].value.iloc[0]["Frame"], "F07")

    def test_filtered_search_midnight_and_clear(self):
        ui = self.ui
        ui.selectbox(key="kind").set_value("Truck").run()
        self.assertEqual(len(ui.dataframe[0].value), 4)
        ui.selectbox(key="kind").set_value("Person")
        ui.selectbox(key="start").set_value("2026-12-20T23:59:30+05:30")
        ui.selectbox(key="end").set_value("2026-12-21T00:00:00+05:30").run()
        self.assertEqual(ui.dataframe[0].value["Frame"].tolist(), ["F11", "F10"])
        next(b for b in ui.button if b.label == "Clear").click().run()
        self.assertEqual(len(ui.dataframe[0].value), 12)
