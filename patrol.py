"""Index observed activity and evaluate the gate rule for the current replay."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parent
THRESHOLDS = range(30, 301, 30)


def read_frames():
    return json.loads((ROOT / "gate.json").read_text(encoding="utf-8"))


def index_patrol(frames):
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE frames(id TEXT PRIMARY KEY, ts INTEGER, object TEXT, record TEXT)")
    db.execute("CREATE INDEX by_time ON frames(ts)")
    db.execute("CREATE INDEX by_object ON frames(object, ts)")
    previous = {}
    last_time = None
    seconds = entries = 0
    evidence = []
    for frame in frames:
        now = datetime.fromisoformat(frame["time"])
        if now.tzinfo is None or (last_time and now <= last_time):
            raise ValueError("Frame times require an offset and strictly increasing order")
        if not 0 <= frame["battery"] <= 100 or frame["altitude"] < 0:
            raise ValueError("Invalid telemetry")
        if frame["object"] and not frame.get("track"):
            raise ValueError("A visible object requires a local track")
        event = "Observation"
        gate = frame["zone"] == "Main gate"
        same_track = frame.get("track") == previous.get("track")
        if not gate:
            event = "Gate out of view"
        elif frame["object"] == "truck":
            direction = frame.get("direction")
            if direction == "in" and not (same_track and previous.get("direction") == "in"):
                entries += 1
                event = f"Truck entry {entries}"
            elif direction == "out":
                event = "Truck exit"
            else:
                event = "Truck sighting"

        quiet = now.hour >= 22 or now.hour < 6
        if gate and quiet and frame["object"] == "person":
            # A link certifies continuous sight through the interval. Never bridge
            # a missing observation, a view change or a new track.
            if (evidence and same_track and frame.get("continuous_from") == previous["id"]
                    and now - last_time <= timedelta(seconds=30)):
                seconds += int((now - last_time).total_seconds())
                evidence.append(frame["id"])
            else:
                seconds, evidence = 0, [frame["id"]]
            event = "Gate presence" if seconds else "Person sighted"
        else:
            seconds, evidence = 0, []
        row = dict(frame, event=event, entries=entries, seconds=seconds, evidence=evidence)
        db.execute("INSERT INTO frames VALUES (?,?,?,?)",
                   (frame["id"], int(now.timestamp()), frame["object"], json.dumps(row)))
        previous, last_time = frame, now
    db.commit()
    return db


def search(db, kind=None, start=None, end=None):
    query, args = "SELECT record FROM frames WHERE 1=1", []
    if kind:
        query += " AND object = ?"
        args.append("truck" if kind == "pickup" else kind)
    if start:
        query += " AND ts >= ?"
        args.append(datetime.fromisoformat(start).timestamp())
    if end:
        query += " AND ts <= ?"
        args.append(datetime.fromisoformat(end).timestamp())
    return [json.loads(record) for record, in db.execute(query + " ORDER BY ts", args)]


def first_alert(rows, threshold):
    if threshold not in THRESHOLDS:
        raise ValueError("Choose a threshold from 30 to 300 seconds in 30-second steps")
    for row in rows:
        if row["seconds"] >= threshold:
            return {"rule": "Gate loitering", "time": row["time"], "id": row["id"],
                    "evidence": row["evidence"], "seconds": row["seconds"]}
    return None


def schematic(row):
    return (ROOT / "property.svg").read_text(encoding="utf-8").format(
        view="" if row["zone"] == "Main gate" else "translate(-220 -82) scale(.91 1)",
        person="inline" if row["object"] == "person" else "none",
        truck="inline" if row["object"] == "truck" else "none",
        truck_y=121 if row["event"] == "Truck sighting" else 175,
        angle=180 if row.get("direction") == "out" else 0,
    )
