"""
Door to Gate — type a flight number, get the time to leave home.

Run:  python app.py   then open http://localhost:5000
"""
import os
from datetime import datetime, timedelta

from flask import Flask, jsonify, render_template, request

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import planner
import sources

app = Flask(__name__)


@app.get("/")
def index():
    return render_template("index.html")


@app.post("/api/plan")
def api_plan():
    body = request.get_json(force=True) or {}
    flight_no = (body.get("flight") or "").strip()
    if not flight_no:
        return jsonify(error="Enter a flight number, e.g. B6 1234."), 400

    try:
        flight = sources.lookup_flight(flight_no, body.get("date") or None)
    except sources.LookupError_ as e:
        return jsonify(error=str(e)), 404
    except Exception as e:
        return jsonify(error=f"Flight lookup failed: {e}"), 502

    # Where you're starting from: browser location, else a typed address.
    if body.get("lat") is not None and body.get("lon") is not None:
        origin = (float(body["lat"]), float(body["lon"]))
    elif body.get("home"):
        origin = body["home"]
    else:
        return jsonify(error="Allow location access or type a starting address."), 400

    if flight["airport_lat"] is not None:
        dest = (flight["airport_lat"], flight["airport_lon"])
    else:
        dest = f"{flight['airport_name']} airport"
    if flight["terminal"]:
        dest = f"{flight['airport_name']} Terminal {flight['terminal']}"  # drop-off at the right terminal

    prefs = {
        "bags": bool(body.get("bags", False)),
        "online_checkin": bool(body.get("online_checkin", True)),
        "lane": body.get("lane", "standard"),
        "lounge": float(body.get("lounge", 30)),
        "gate_buffer": float(body.get("gate_buffer", 10)),
        "risk": body.get("risk", "balanced"),
        "mode": body.get("mode", "drive"),
        "usual_travel": float(body.get("usual_travel", 25)),
    }

    sec_now, checkpoint = (None, None)
    if flight["airport_iata"] == "BOS":
        sec_now, checkpoint = sources.bos_security_wait(flight["terminal"], flight["gate"], prefs["lane"])

    walk = 10
    if flight["airport_iata"] == "BOS":
        area = sources.bos_area(flight["terminal"], flight["gate"])
        walk = sources.BOS_WALK.get(area, 10)

    trip = {
        "departure": flight["departure"],
        "international": flight["international"],
        "boarding_minutes": 50 if flight["international"] else 40,
        "walk_minutes": walk,
    }

    cache = {}

    def travel(leave_at):
        # Round to 5 minutes so the solver doesn't call Google on every tiny change.
        key = leave_at.replace(second=0, microsecond=0, minute=leave_at.minute // 5 * 5)
        if key not in cache:
            cache[key] = sources.drive_minutes(origin, dest, key)
        return cache[key]

    live = {"travel": travel, "security_now": sec_now, "now": datetime.now(flight["departure"].tzinfo)}

    result = planner.plan(trip, prefs, live)

    # Optional "what if I leave at HH:MM?"
    if body.get("leave_at"):
        h, m = map(int, body["leave_at"].split(":"))
        leave = flight["departure"].replace(hour=h, minute=m, second=0, microsecond=0)
        if leave > flight["departure"]:
            leave -= timedelta(days=1)
        result["what_if"] = planner.what_if(leave, trip, prefs, live)

    f = dict(flight)
    for k in ("departure", "scheduled"):
        f[k] = f[k].isoformat() if f[k] else None
    result["flight"] = f
    result["security_live"] = {"minutes": round(sec_now) if sec_now is not None else None, "checkpoint": checkpoint}
    return jsonify(result)


if __name__ == "__main__":
    app.run(debug=True, port=int(os.getenv("PORT", 5000)))
