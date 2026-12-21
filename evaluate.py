"""Batch comparison of the deployed rules and hybrid. No Streamlit session required."""
import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
from getpass import getpass
import hashlib
import json
import math
import os
from pathlib import Path
from statistics import mean
from time import perf_counter, sleep
from typing import Literal

from openai import APIStatusError
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from garden import (MODEL, PROMPT, assess, combined_result, fingerprint, observations,
                    request_model, rules_result)
from patrol import THRESHOLDS


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_min_length=1, str_strip_whitespace=True)


class Profile(Strict):
    occupancy: Literal["home", "away", "unknown"]
    visitor: str | None = None
    activity: str | None = None
    zone: str | None = None
    from_: str | None = Field(default=None, alias="from")
    until: str | None = None
    visitor_entrance: str | None = None
    restricted_zones: list[str]
    loiter_seconds: int = 120


class Frame(Strict):
    id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
    time: str
    position: str
    altitude: float = Field(ge=0, allow_inf_nan=False)
    battery: float = Field(ge=0, le=100, allow_inf_nan=False)
    zone: str
    object: str | None
    track: str | None = None
    action: str
    text: str
    continuous_from: str | None = None
    direction: Literal["in", "out"] | None = None
    color: str | None = None
    type: str | None = None


class Expected(Strict):
    label: Literal["expected", "unexpected", "suspicious"]
    confidence: Literal["low", "medium", "high"]
    alert: bool


class Case(Strict):
    id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
    profile: Profile
    frames: list[Frame] = Field(min_length=1)
    expected: Expected


def timestamp(value):
    when = datetime.fromisoformat(value)
    if when.tzinfo is None:
        raise ValueError("Use a date, time and UTC offset")
    return when


def load_cases(data):
    cases = TypeAdapter(list[Case]).validate_json(data)
    if not cases or len({c.id for c in cases}) != len(cases):
        raise ValueError("Supply a nonempty array with unique case IDs")
    for case in cases:
        p = case.profile
        visit = (p.visitor, p.activity, p.zone, p.from_, p.until, p.visitor_entrance)
        if any(visit) and (not all(visit) or timestamp(p.from_) >= timestamp(p.until)):
            raise ValueError(f"{case.id} needs a complete visit window or all visit fields null")
        if p.loiter_seconds not in THRESHOLDS:
            raise ValueError(f"{case.id} needs loiter_seconds from 30 to 300 in steps of 30")
        seen = set()
        previous = None
        for f in case.frames:
            now = timestamp(f.time)
            if f.id in seen or (previous and now <= previous):
                raise ValueError(f"{case.id} needs unique frame IDs in increasing time order")
            if f.object and not f.track:
                raise ValueError(f"{case.id} needs a local track for every visible object")
            seen.add(f.id)
            previous = now
    return cases


def cost(response, rates):
    usage = response.get("usage") or {}
    for value in (usage.get("cost_usd"), response.get("cost_usd"), usage.get("cost")):
        if type(value) in (int, float) and math.isfinite(value) and value >= 0:
            return value, "provider"
    tokens = (usage.get("prompt_tokens"), usage.get("completion_tokens"))
    if rates and all(type(n) is int and n >= 0 for n in tokens):
        return sum(n * rate for n, rate in zip(tokens, rates)) / 1_000_000, "estimated"
    return None, "unknown"


def attempt(facts, key, baseline, rates):
    # Store the SDK response before parsing the model's JSON or checking citations.
    response = {}
    start = perf_counter()
    if baseline is None:
        result = rules_result(facts)
        ai = failure = None
        usd, basis = 0, "no API call"
    else:
        def live(case, credential):
            try:
                return request_model(case, credential, capture=response.update)
            except APIStatusError as exc:
                response.update(http_status=exc.status_code,
                                body=exc.response.text.replace(credential.strip(), "[redacted]"))
                raise

        ai, failure = assess(facts, key, live, allow_recording=False)
        result = combined_result(baseline, ai) if ai else None
        usd, basis = cost(response, rates)
    return {"latency_ms": round((perf_counter() - start) * 1000, 3),
            "response": response or None, "failure": failure, "cost_usd": usd, "cost_basis": basis,
            "ai": ai.model_dump() if ai else None,
            "result": result.model_dump() if result else None}, result


def disagrees(a, b):
    return (a.label, a.alert) != (b.label, b.alert)


def review_row(record, result, baseline, expected):
    ai = record["ai"]
    row = {k: record[k] for k in ("case", "mode", "run", "failure", "latency_ms", "cost_usd", "cost_basis")}
    row.update(expected_label=expected.label, expected_alert=expected.alert,
               expected_confidence=expected.confidence, unsupported_claims="")
    if result:
        row.update(label=result.label, alert=result.alert, confidence=result.confidence,
                   severity=result.severity, evidence=" ".join(result.evidence),
                   correct_label=result.label == expected.label,
                   confidence_match=result.confidence == expected.confidence,
                   missed_alert=expected.alert and not result.alert,
                   false_alert=not expected.alert and result.alert,
                   disagreement=disagrees(result, baseline))
    if ai:
        row.update(ai_label=ai["label"], ai_alert=ai["alert"],
                   raw_disagreement=(ai["label"], ai["alert"]) != (baseline.label, baseline.alert),
                   ai_only_false_alert=not expected.alert and not baseline.alert and ai["alert"])
    return row


def summarize(rows):
    valid = [r for r in rows if not r["failure"]]
    missing = sum(r["cost_usd"] is None for r in rows)
    subtotal = round(sum(r["cost_usd"] or 0 for r in rows), 10)

    def count(field):
        return sum(bool(r.get(field)) for r in valid)

    return dict(attempts=len(rows), valid=len(valid), failures=len(rows) - len(valid),
                correct_labels=count("correct_label"), confidence_matches=count("confidence_match"),
                expected_alerts=count("expected_alert"), expected_no_alerts=len(valid) - count("expected_alert"),
                missed_alerts=count("missed_alert"), false_alerts=count("false_alert"),
                ai_only_false_alerts=count("ai_only_false_alert"), disagreements=count("disagreement"),
                raw_disagreements=count("raw_disagreement"), mean_latency_ms=round(mean(r["latency_ms"] for r in rows), 3),
                unknown_costs=missing, known_usd=subtotal, total_usd=None if missing else subtotal,
                cost_basis=dict(Counter(r["cost_basis"] for r in rows)))


def evaluate(cases, key, out, rates):
    rows = []
    variations = []
    next_request = 0
    with (out / "responses.jsonl").open("x", encoding="utf-8") as log:
        for case in cases:
            facts = observations(case.model_dump(by_alias=True, exclude_unset=True))
            baseline = None
            for run in range(6):
                if run:
                    # Space request starts for the free plan. Exclude this wait from latency.
                    sleep(max(0, next_request - perf_counter()))
                    next_request = perf_counter() + 6.1
                record, result = attempt(facts, key, baseline, rates)
                if run == 0:
                    baseline = result
                record.update(case=case.id, run=run, mode="hybrid" if run else "rules",
                              input_sha256=fingerprint(facts))
                print(json.dumps(record), file=log, flush=True)
                rows.append(review_row(record, result, baseline, case.expected))
                print(case.id, run, record["failure"] or "ok", flush=True)
            hybrid = rows[-5:]
            labels = Counter(r["label"] for r in hybrid if not r["failure"])
            variations.append(dict(case=case.id, labels=dict(labels), label_changed=len(labels) > 1,
                                   alerts=sum(bool(r.get("alert")) for r in hybrid), **summarize(hybrid)))
    with (out / "review.csv").open("x", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        writer.writeheader()
        writer.writerows(rows)
    return {"rules": summarize(rows[::6]), "hybrid": summarize([r for r in rows if r["run"]]),
            "by_repetition": [summarize(rows[i::6]) for i in range(1, 6)],
            "cases": variations}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="JSON array of cases")
    parser.add_argument("--out", type=Path, help="new directory, defaults to evaluation-runs/<UTC timestamp>")
    parser.add_argument("--usd-per-million", nargs=2, type=float, metavar=("INPUT", "OUTPUT"))
    args = parser.parse_args(argv)
    rates = args.usd_per_million
    if rates and any(not math.isfinite(r) or r < 0 for r in rates):
        parser.error("Rates must be finite and nonnegative")
    try:
        data = args.file.read_bytes()
        cases = load_cases(data)
    except ValidationError as exc:
        parser.error(str(exc.errors(include_input=False, include_url=False)))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    key = os.getenv("EXPLABS_API_KEY") or getpass("Experiential Labs API key (hidden): ")
    if not key.strip() or not key.strip().isascii() or any(c.isspace() for c in key.strip()):
        parser.error("Supply a local API key without spaces")
    now = datetime.now(timezone.utc)
    out = args.out or Path("evaluation-runs") / now.strftime("%Y%m%dT%H%M%S%fZ")
    try:
        out.mkdir(parents=True, exist_ok=False)
    except OSError as exc:
        parser.error(str(exc))
    print(f"Saving {len(cases) * 5} model attempts and {len(cases)} rule runs to {out.resolve()}")
    report = evaluate(cases, key, out, rates)
    report.update(model=MODEL, started=now.isoformat(), usd_per_million=rates,
                  prompt_sha256=hashlib.sha256(PROMPT.encode()).hexdigest(),
                  file_sha256=hashlib.sha256(data).hexdigest())
    (out / "summary.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    for mode in ("rules", "hybrid"):
        print(mode, json.dumps(report[mode], indent=2))
    return int(report["hybrid"]["failures"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())
