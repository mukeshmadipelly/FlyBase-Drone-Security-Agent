"""Compare the same garden observation against two different approach histories."""
from contextlib import closing
from datetime import datetime
import hashlib
import json
import re
from typing import Literal

from openai import APIError, OpenAI
from pydantic import BaseModel, ConfigDict, ValidationError

from patrol import ROOT, first_alert, index_patrol, search

MODEL = "gpt-6-luna"
SEVERITY = {
    "none": "No alert.",
    "low": "Minor anomaly. Routine follow-up can wait.",
    "medium": "Credible access or boundary concern. Verify promptly. No immediate danger observed.",
    "high": "Possible immediate harm to people or property, including smoke or fire. Alert immediately.",
}
RUBRIC = "\n".join(f"{level.title()} — {meaning}" for level, meaning in SEVERITY.items())
PROMPT = """You assess a simulated residential patrol for a homeowner. Review the whole
sequence. Decide whether activity is expected, unexpected or suspicious, and independently
whether it warrants a homeowner alert. Match permissions to time, place and action.
Expected means the current person matches a scheduled activity in the profile by time,
place and action, with no observed contradiction of the stated entrance and no suspicious activity.
Unexpected means no scheduled activity matches and there is no suspicious activity.
Looking harmless does not make activity expected.
Suspicious means the history shows a boundary breach, forced or restricted access,
an observed entry-route mismatch during a scheduled visit, unscheduled entry while
occupancy is 'away' or during quiet hours, loitering or a safety hazard.
A visit includes its start and excludes its end. An observed person entry requires
object 'person' with action 'enter' or 'walks in through the open main gate', or
object 'person' with direction 'in'. Climbing and forced access take precedence.
An entry-route mismatch means the entry zone differs from visitor_entrance during
the visit window. An unscheduled entry falls outside any visit window.
A truck entry is counted separately when object 'truck' has direction 'in' at
'Main gate', unless the immediately preceding frame has the same track and direction 'in'.
Quiet hours run from 22:00 inclusive to 06:00 exclusive in the frame's local time.
Loitering means continuous observed presence of a person at 'Main gate' during
quiet hours reaching at least profile.loiter_seconds (default 120 seconds,
allowed 30 through 300 in 30-second steps). The first observation counts zero.
Each link adds the whole seconds elapsed since the immediately preceding frame
only when both observations qualify, the track matches, continuous_from equals
that preceding frame's ID and the interval is at most 30 seconds.
Any break resets the timer to zero. Unobserved time never counts.
Weigh earlier activity as well as the current activity. A camera turn breaks continuity.
Never identify someone or assume two tracks are the same person. Do not infer intent
as fact. The profile describes expectations, not proof of anybody's permission.
Describe whether the activity and approach match or differ from the schedule and
expected route. Never assert that entry or a person was authorized, unauthorized,
permitted or illegal. Keep permission and identity explicitly unknown after a gap.
Cite every supplied observation by its ID in evidence. Keep IDs out of prose. State one short inference,
one remaining unknown and one proportionate recommendation. Use severity 'none'
when there is no alert. Confidence describes support for the assessment, not severity.
Reply only with a JSON object. Use these exact keys and lowercase choices:
label (expected/unexpected/suspicious), confidence (low/medium/high), alert (boolean),
severity (none/low/medium/high), evidence (array of all supplied frame ID strings once each),
inference, unknown, recommendation (one sentence each). No markdown or extra keys.
Choose severity from potential consequences and urgency, separately from confidence.
An unexplained boundary breach warrants prompt verification even when identity is unknown.
""" + RUBRIC


class RejectedAssessment(ValueError):
    """Only these fixed messages are safe to display. Never echo raw provider errors."""


class Assessment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    label: Literal["expected", "unexpected", "suspicious"]
    confidence: Literal["low", "medium", "high"]
    alert: bool
    severity: Literal["none", "low", "medium", "high"]
    evidence: list[str]
    inference: str
    unknown: str
    recommendation: str


def paired_inputs():
    scenario = json.loads((ROOT / "garden.json").read_text(encoding="utf-8"))
    return [
        {"profile": scenario["profile"], "frames": [approach, *scenario["shared"]]}
        for approach in scenario["approaches"]
    ]


def observations(case):
    # The answer key, scenario name and the captions never enter the assessment.
    return {"profile": case["profile"],
            "frames": [{k: v for k, v in row.items() if k != "text"} for row in case["frames"]]}


def fingerprint(case):
    payload = json.dumps(observations(case), sort_keys=True).encode()
    return hashlib.sha256(payload).hexdigest()


def in_window(profile, when):
    return (bool(profile.get("from") and profile.get("until"))
            and datetime.fromisoformat(profile["from"]) <= when < datetime.fromisoformat(profile["until"]))


# Controlled action values, including the original public fixture vocabulary.
# Only structured fields are inspected. Captions never trigger a rule.
CLIMBS = {"climb_fence", "climb_wall", "climb_gate", "climbs over the perimeter fence into the property"}
ENTRIES = {"enter", "walks in through the open main gate"}
FORCED = {"force_entry", "force_door", "force_window", "break_lock", "break_window"}


def rule_check(case):
    facts = observations(case)
    profile, rows = facts["profile"], facts["frames"]
    current = rows[-1]
    when = datetime.fromisoformat(current["time"])
    matched = (in_window(profile, when) and current["object"] == "person"
               and current["zone"] == profile["zone"] and current.get("action") == profile["activity"])
    triggers = []
    for row in rows:
        kind, action = row["object"], row.get("action", "")
        if kind in ("smoke", "fire"):
            triggers.append((row["id"], "Safety hazard"))
        if kind in ("person", "car", "truck", "vehicle") and row["zone"] in profile["restricted_zones"]:
            triggers.append((row["id"], "Restricted zone"))
        if kind != "person":
            continue
        if action in CLIMBS:
            triggers.append((row["id"], "Boundary climbing"))
        elif action in FORCED:
            triggers.append((row["id"], "Forced access"))
        elif action in ENTRIES or row.get("direction") == "in":
            entry = datetime.fromisoformat(row["time"])
            if in_window(profile, entry):
                if row["zone"] != profile["visitor_entrance"]:
                    triggers.append((row["id"], "Entry outside expected route"))
            elif profile["occupancy"] == "away" or entry.hour >= 22 or entry.hour < 6:
                triggers.append((row["id"], "Unscheduled entry while away or during quiet hours"))
    if any(row.get("continuous_from") for row in rows):
        with closing(index_patrol(rows)) as db:
            loitering = first_alert(search(db), profile.get("loiter_seconds", 120))
        if loitering:
            triggers.extend((fid, "Gate loitering") for fid in loitering["evidence"])
    return matched, triggers


def rules_result(case):
    matched, triggers = rule_check(case)
    hazard = any(reason == "Safety hazard" for _, reason in triggers)
    if triggers:
        return Assessment(
            label="suspicious", confidence="high", alert=True,
            severity="high" if hazard else "medium",
            evidence=list(dict.fromkeys(fid for fid, _ in triggers)),
            inference="Possible immediate safety hazard." if hazard else
                      ", ".join(dict.fromkeys(reason for _, reason in triggers)) + ".",
            unknown="Cause and current extent unknown." if hazard else "Identity and permission unknown.",
            recommendation="Alert the homeowner immediately." if hazard else "Verify access promptly.",
        )
    return Assessment(
        label="expected" if matched else "unexpected", confidence="medium", alert=False,
        severity="none", evidence=[case["frames"][-1]["id"]],
        inference="Current activity matches the visit window." if matched else "No matching scheduled activity.",
        unknown="Identity and permission are unconfirmed.", recommendation="Continue monitoring.",
    )


def validate_result(case, result):
    assessment = Assessment.model_validate(result)
    expected = {f["id"] for f in case["frames"]}
    if set(assessment.evidence) != expected or len(assessment.evidence) != len(expected):
        raise RejectedAssessment("Evidence failed validation")
    if assessment.alert != (assessment.severity != "none"):
        raise RejectedAssessment("Severity failed validation")
    for text in (assessment.inference, assessment.unknown, assessment.recommendation):
        if not text.strip() or len(text) > 600 or re.search(r"\b[A-Za-z]+\d{2,}\b", text):
            raise RejectedAssessment("Assessment text failed validation")
    # These paired inputs establish a visitor schedule, never individual permission.
    if re.search(r"\b(?:was|is|were|are)\s+(?:not\s+)?(?:un)?authori[sz]ed\b",
                 assessment.inference, re.I):
        raise RejectedAssessment("Unsupported permission claim")
    return assessment


def request_model(case, key, *, capture=None):
    # Only the server can supply credentials. Never take a destination from the browser.
    if not isinstance(key, str) or not key.strip().isascii() or any(ch.isspace() for ch in key.strip()):
        raise RejectedAssessment("Invalid server credential format")
    schema = Assessment.model_json_schema()
    schema["properties"]["evidence"]["items"]["enum"] = [f["id"] for f in case["frames"]]
    with OpenAI(api_key=key.strip(), base_url="https://api.experientiallabs.ai/v1",
                timeout=18, max_retries=0) as client:
        response = client.chat.completions.create(
            model=MODEL,
            messages=[{"role": "system", "content": PROMPT},
                      {"role": "user", "content": json.dumps(observations(case))}],
            response_format={"type": "json_schema", "json_schema": {
                "name": "assessment", "strict": True, "schema": schema}},
            max_tokens=1600,
        )
    if capture is not None:
        capture(response.model_dump(mode="json"))
    if not response.choices:
        raise RejectedAssessment("No assessment returned")
    choice = response.choices[0]
    if choice.finish_reason == "length":
        raise RejectedAssessment("Model response truncated")
    content = choice.message.content
    if not isinstance(content, str) or not content.strip():
        raise RejectedAssessment("Empty model response")
    return json.loads(content)


def assess(case, key, request=request_model, *, allow_recording=True):
    if key:
        try:
            return validate_result(case, request(case, key)), None
        except RejectedAssessment as exc:
            reason = str(exc)
        except APIError as exc:
            reason = {400: "Provider rejected the request", 401: "Provider authentication failed",
                      403: "Provider access denied", 429: "Quota or rate limit reached"}.get(
                          getattr(exc, "status_code", None), "Provider unavailable")
        except json.JSONDecodeError:
            reason = "Invalid JSON response"
        except ValidationError:
            reason = "Response schema failed validation"
        except (ValueError, TypeError, IndexError, AttributeError, TimeoutError):
            reason = "Model request failed"
    else:
        reason = "Live model not configured"
    if not allow_recording:
        return None, reason
    recordings = json.loads((ROOT / "recordings.json").read_text(encoding="utf-8"))
    recorded = recordings.get(fingerprint(case))
    if recorded is None:
        return None, reason
    return validate_result(case, recorded), reason


def combined_result(rules, ai):
    levels = list(SEVERITY)
    if rules.alert and (ai is None or levels.index(rules.severity) >= levels.index(ai.severity)):
        return rules
    return ai if ai is not None else rules


def run_evaluation(cases, key, request=request_model, *, rules_only=False):
    """One fresh decision per input. Never substitute a recording for a failed call."""
    runs = []
    for case in cases:
        rules = rules_result(case)
        if rules_only:
            ai, error = None, None
        else:
            ai, error = assess(case, key, request, allow_recording=False)
        runs.append({"input": fingerprint(case), "rules": rules, "ai": ai,
                     "result": None if error else combined_result(rules, ai),
                     "source": "failed" if error else "live", "failure": error})
    return {"runs": runs, "failures": sum(r["failure"] is not None for r in runs)}
