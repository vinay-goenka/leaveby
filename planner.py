"""
Planning maths: turns flight info + live numbers into a leave-by time.

Everything here is pure Python (no network), so it is easy to test.
Each step of the journey is a (typical_minutes, spread_minutes) pair.
"How safe to play it" adds k * spread to every step:
    tight = typical day, balanced = slower-than-usual day, relaxed = most bad days.
"""
from datetime import datetime, timedelta

RISK = {"tight": 0.0, "balanced": 0.6, "relaxed": 1.25}
WORST_CASE_K = 1.6

STEP_NAMES = {
    "travel": "Travel to the airport",
    "curb": "Curb to check-in / security",
    "checkin": "Check-in & bag drop",
    "security": "Security",
    "lounge": "Lounge / food",
    "walk": "Walk to gate",
    "gate": "At gate before boarding",
}


# ---------- seasonal / time-of-day models (used when no live number exists) ----------

def season_factor(day):
    m, d = day.month, day.day
    if (m == 12 and d >= 18) or (m == 1 and d <= 4):
        return 1.35, "holiday peak"
    if m == 11 and 20 <= d <= 30:
        return 1.35, "Thanksgiving peak"
    if (m == 6 and d >= 20) or m == 7 or (m == 8 and d <= 15):
        return 1.2, "summer peak"
    if m == 3 and 8 <= d <= 25:
        return 1.12, "spring break"
    return 1.0, ""


def busy_day(t):
    # Sun, Mon, Thu, Fri are the busiest flying days
    return 1.1 if t.weekday() in (6, 0, 3, 4) else 1.0


def hour_of(t):
    return t.hour + t.minute / 60


def model_security_wait(at, lane, international):
    h = hour_of(at)
    if 4.5 <= h < 8.5:
        base = 26
    elif 8.5 <= h < 11:
        base = 19
    elif 11 <= h < 15:
        base = 14
    elif 15 <= h < 19.5:
        base = 21
    else:
        base = 9
    lane_factor = {"standard": 1.0, "precheck": 0.38, "clear": 0.25}[lane]
    wait = base * season_factor(at)[0] * busy_day(at) * lane_factor
    if international:
        wait *= 1.1
    return max(4.0, wait)


def model_checkin(at, bags, online, international):
    if bags:
        wait = (22 if international else 12) * season_factor(at)[0] * busy_day(at)
        if 4.5 <= hour_of(at) < 8.5 or 15 <= hour_of(at) < 19.5:
            wait *= 1.3
        if online:
            wait *= 0.65
        return wait
    if not online:
        return 15 if international else 6
    return 0.0


def model_traffic_factor(t):
    """Used only if the live traffic lookup fails."""
    h, weekday = hour_of(t), t.weekday() < 5
    if not weekday:
        return 1.15 if 11 <= h < 19 else 1.0
    if 6.5 <= h < 9.5:
        return 1.45
    if 15.5 <= h < 19:
        return 1.55
    if 9.5 <= h < 15.5:
        return 1.15
    return 1.0


# ---------- the plan ----------

def build_steps(leave, trip, prefs, live):
    """
    leave: datetime you leave home
    trip:  dict from the flight lookup (departure, international, walk_minutes, ...)
    prefs: dict (bags, online_checkin, lane, lounge, gate_buffer, mode)
    live:  callables / numbers for live data:
           live["travel"](leave) -> minutes or None
           live["security_now"] -> minutes or None (valid only near 'now')
    """
    steps = {}
    sources = {}

    travel = live["travel"](leave) if live.get("travel") else None
    if travel is not None:
        steps["travel"] = (travel, travel * 0.1)
        sources["travel"] = "live traffic"
    else:
        guess = prefs.get("usual_travel", 25) * model_traffic_factor(leave)
        steps["travel"] = (guess, guess * 0.3)
        sources["travel"] = "rush-hour estimate"
    if prefs.get("mode") == "rideshare":
        t, s = steps["travel"]
        steps["travel"] = (t + 7, s + 5)  # waiting for the car
    if prefs.get("mode") == "park":
        t, s = steps["travel"]
        steps["travel"] = (t + 12, s + 5)  # parking + shuttle

    steps["curb"] = (4, 2)
    at = leave + timedelta(minutes=steps["travel"][0] + 4)

    ci = model_checkin(at, prefs["bags"], prefs["online_checkin"], trip["international"])
    if ci > 0:
        steps["checkin"] = (ci, ci * 0.6)
        at += timedelta(minutes=ci)

    # Live security wait is only meaningful if you'll be there soon.
    live_sec = live.get("security_now")
    now = live.get("now", datetime.now(at.tzinfo))
    if live_sec is not None and abs((at - now).total_seconds()) < 2.5 * 3600:
        steps["security"] = (live_sec, max(3, live_sec * 0.35))
        sources["security"] = "live checkpoint data"
    else:
        sec = model_security_wait(at, prefs["lane"], trip["international"])
        steps["security"] = (sec, sec * 0.7)
        sources["security"] = "time-of-day estimate"

    steps["lounge"] = (prefs["lounge"], 0)
    w = trip["walk_minutes"]
    steps["walk"] = (w, w * 0.2)
    steps["gate"] = (prefs["gate_buffer"], 0)
    return steps, sources


def total_minutes(steps, k):
    return sum(t + k * s for t, s in steps.values())


def plan(trip, prefs, live):
    departure = trip["departure"]
    boarding = departure - timedelta(minutes=trip["boarding_minutes"])
    k = RISK[prefs.get("risk", "balanced")]

    # Traffic depends on when you leave, and when you leave depends on traffic,
    # so go round a few times until it settles.
    leave = boarding - timedelta(minutes=150)
    for _ in range(3):
        steps, sources = build_steps(leave, trip, prefs, live)
        leave = boarding - timedelta(minutes=total_minutes(steps, k))

    warnings = []
    if prefs["bags"]:
        cutoff = departure - timedelta(minutes=60 if trip["international"] else 45)
        to_counter = sum(steps[x][0] + k * steps[x][1] for x in ("travel", "curb"))
        at_counter = leave + timedelta(minutes=to_counter)
        if at_counter > cutoff:
            shift = (at_counter - cutoff).total_seconds() / 60 + 5
            leave -= timedelta(minutes=shift)
            warnings.append(f"Moved {round(shift)} min earlier to reach bag drop before its cutoff.")

    now = live.get("now", datetime.now(departure.tzinfo))
    if leave < now:
        warnings.append("The ideal leave time has passed — leave now and skip some lounge time.")

    worst_steps, _ = build_steps(leave, trip, prefs, live)
    worst_leave = boarding - timedelta(minutes=total_minutes(worst_steps, WORST_CASE_K))
    best_leave = boarding - timedelta(minutes=total_minutes(worst_steps, 0))

    timeline, clock = [], leave
    for key, (t, s) in steps.items():
        mins = t + k * s
        if mins < 0.5:
            continue
        timeline.append({
            "step": STEP_NAMES[key],
            "minutes": round(mins),
            "start": clock.isoformat(),
            "end": (clock + timedelta(minutes=mins)).isoformat(),
            "source": sources.get(key, ""),
        })
        clock += timedelta(minutes=mins)

    return {
        "leave_by": leave.isoformat(),
        "leave_window": {"worst_case": worst_leave.isoformat(), "best_case": best_leave.isoformat()},
        "boarding": boarding.isoformat(),
        "door_to_gate_minutes": round((boarding - leave).total_seconds() / 60),
        "timeline": timeline,
        "warnings": warnings,
    }


def what_if(leave, trip, prefs, live):
    """If you leave at `leave`, how much airport/lounge time do you get?"""
    boarding = trip["departure"] - timedelta(minutes=trip["boarding_minutes"])
    p = dict(prefs, lounge=0, gate_buffer=0)
    steps, _ = build_steps(leave, trip, p, live)
    typical = total_minutes(steps, 0)
    bad = total_minutes(steps, WORST_CASE_K)
    spare = (boarding - leave).total_seconds() / 60 - typical - prefs["gate_buffer"]
    spare_bad = (boarding - leave).total_seconds() / 60 - bad - prefs["gate_buffer"]

    if spare < 0:
        verdict = "You could miss boarding"
    elif spare_bad < 0:
        verdict = "Risky — fine on a normal day, late on a bad one"
    elif spare < prefs["lounge"] * 0.6:
        verdict = "Tight — less lounge time than you wanted"
    else:
        verdict = "Comfortable"
    arrive_airport = leave + timedelta(minutes=steps["travel"][0])
    return {
        "leave_at": leave.isoformat(),
        "verdict": verdict,
        "lounge_minutes": max(0, round(spare)),
        "lounge_minutes_bad_day": max(0, round(spare_bad)),
        "arrive_airport": arrive_airport.isoformat(),
        "time_at_airport_minutes": max(0, round((boarding - arrive_airport).total_seconds() / 60)),
    }
