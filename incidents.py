"""One simulated incident per replay, shared by both assessment modes."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import json

from garden import Assessment, combined_result, rules_result
from patrol import ROOT


def load_scenario(name):
    data = json.loads((ROOT / "incidents.json").read_text(encoding="utf-8"))
    return {"profile": data["profile"], "frames": data[name]}


@dataclass
class Incident:
    profile: dict
    frames: list = field(default_factory=list)
    alert: Assessment | None = None
    request: dict | None = None
    resolved: bool = False

    def observe(self, frame):
        self.frames.append(frame)
        rules = rules_result({"profile": self.profile, "frames": self.frames})
        if rules.alert:
            self.alert = combined_result(rules, self.alert)

    def reinspect(self, outcome):
        if self.request or self.resolved or not self.alert:
            return
        original = next(f for f in self.frames if f["id"] == self.alert.evidence[0])
        if self.frames[-1]["zone"] == original["zone"]:
            return
        if outcome not in ("Accepted", "Rejected"):
            raise ValueError("Unknown simulator outcome")
        zone = original["zone"]
        self.request = {"zone": zone, "reason": "Coverage lost after " + original["id"],
                        "status": outcome}
        if outcome == "Rejected":
            self.request.update(reason_denied="Drone busy",
                                unknown="Current conditions in this zone are unknown.",
                                recommendation="Request a human check from a safe location.")
            return
        now = datetime.fromisoformat(self.frames[-1]["time"]) + timedelta(seconds=30)
        self.observe({"id": original["id"] + "-R", "time": now.isoformat(), "zone": zone,
                      "source": "Simulated reinspection", "position": "East lawn",
                      "altitude": 24, "battery": self.frames[-1]["battery"] - 1,
                      "object": None, "action": "no visible activity",
                      "text": "No visible activity on this pass. The gap remains unexplained."})

    def resolve_by_human(self):
        if self.alert:
            self.resolved = True
