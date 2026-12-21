"""Compare the same garden observation against two different approach histories."""
from datetime import datetime
import hashlib
import json
import re
from typing import Literal

from openai import APIError, OpenAI
from pydantic import BaseModel, ConfigDict

from patrol import ROOT

MODEL = "gpt-6-luna"
PROMPT = """You assess a simulated residential patrol for a homeowner. Review the whole
sequence. Decide whether activity is expected, unexpected or suspicious, and independently
whether it warrants a homeowner alert. Match permissions to time, place and action.
Weigh the approach as well as the current activity. A camera turn breaks continuity.
Never identify someone or assume two tracks are the same person. Do not infer intent
as fact. Cite the earlier approach, the coverage gap and the current observation by
their supplied IDs in evidence. Keep IDs out of prose. State one short inference,
one remaining unknown and one proportionate recommendation. Use severity 'none'
when there is no alert. Confidence describes support for the assessment, not severity."""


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


def rule_check(case):
    facts = observations(case)
    profile, rows = facts["profile"], facts["frames"]
    current = rows[-1]
    when = datetime.fromisoformat(current["time"])
    matched = (datetime.fromisoformat(profile["from"]) <= when < datetime.fromisoformat(profile["until"])
               and current["zone"] == profile["zone"] and current["action"] == profile["activity"])
    triggers = []
    for row in rows:
        if row["object"] in ("smoke", "fire"):
            triggers.append((row["id"], "Safety hazard"))
        if row["object"] == "person" and row["zone"] in profile["restricted_zones"]:
            triggers.append((row["id"], "Restricted zone"))
    return matched, triggers


def validate_result(case, result):
    assessment = Assessment.model_validate(result)
    expected = {f["id"] for f in case["frames"]}
    if set(assessment.evidence) != expected or len(assessment.evidence) != len(expected):
        raise ValueError("The cited approach, gap and current frame must belong to this replay.")
    if assessment.alert != (assessment.severity != "none"):
        raise ValueError("Inconsistent alert and severity")
    for text in (assessment.inference, assessment.unknown, assessment.recommendation):
        if not text.strip() or len(text) > 600 or re.search(r"\b[A-Za-z]+\d{2,}\b", text):
            raise ValueError("Invalid assessment text")
    return assessment


def request_model(case, key):
    # Only the server can supply credentials. Never take a destination from the browser.
    with OpenAI(api_key=key, base_url="https://api.experientiallabs.ai/v1",
                timeout=18, max_retries=0) as client:
        response = client.chat.completions.create(
            model=MODEL,
            messages=[{"role": "system", "content": PROMPT},
                      {"role": "user", "content": json.dumps(observations(case))}],
            response_format={"type": "json_schema", "json_schema": {
                "name": "assessment", "strict": True, "schema": Assessment.model_json_schema()}},
            max_tokens=1600,
        )
    return json.loads(response.choices[0].message.content)


def assess(case, key, request=request_model):
    if key:
        try:
            return validate_result(case, request(case, key)), None
        except APIError as exc:
            reason = ("Quota or rate limit reached" if getattr(exc, "status_code", None) == 429
                      else "Provider unavailable")
        except (ValueError, TypeError, IndexError, AttributeError, TimeoutError):
            reason = "Model output failed validation"
    else:
        reason = "Live model not configured"
    recordings = json.loads((ROOT / "recordings.json").read_text(encoding="utf-8"))
    recorded = recordings.get(fingerprint(case))
    if recorded is None:
        return None, reason
    return validate_result(case, recorded), reason
