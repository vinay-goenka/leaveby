"""
Live data sources:
  - AeroDataBox (via RapidAPI): flight number -> departure time, airport, terminal, gate
  - Google Routes API: real-time / predicted driving time
  - Zensors (the feed behind massport.com's wait-times page): live BOS security waits
"""
import os
import re
from datetime import datetime, timezone

import requests

def _key(name):
    """Read a key from .env, ignoring empty values and leftover placeholders."""
    v = os.getenv(name, "").strip()
    return "" if (not v or v.lower().startswith("your")) else v


RAPIDAPI_KEY = _key("RAPIDAPI_KEY")
API_MARKET_KEY = _key("API_MARKET_KEY")  # AeroDataBox via api.market
GOOGLE_MAPS_KEY = _key("GOOGLE_MAPS_KEY")
# Public token embedded in Massport's wait-times widget. If it stops working,
# open the Massport page, find the embed.zensors.live iframe URL and copy its token.
ZENSORS_TOKEN = os.getenv("ZENSORS_TOKEN", "9uBjlxUu2dTQydGHYGtoDYxH5TE0vHOl")

TIMEOUT = 10


class LookupError_(Exception):
    pass


# ---------------- flight ----------------

def _parse_time(block):
    """AeroDataBox times look like {'local': '2026-12-09 18:30-05:00', 'utc': '2026-12-09 23:30Z'}."""
    if not block:
        return None
    if block.get("local"):
        return datetime.fromisoformat(block["local"].replace(" ", "T"))
    if block.get("utc"):
        return datetime.fromisoformat(block["utc"].replace(" ", "T").replace("Z", "+00:00"))
    return None


def lookup_flight(flight_number, date=None):
    """date: 'YYYY-MM-DD' (local) or None for the nearest upcoming flight."""
    number = re.sub(r"\s+", "", flight_number).upper()
    if API_MARKET_KEY:
        base = "https://prod.api.market/api/v1/aedbx/aerodatabox"
        headers = {"x-api-market-key": API_MARKET_KEY}
    elif RAPIDAPI_KEY:
        base = "https://aerodatabox.p.rapidapi.com"
        headers = {"X-RapidAPI-Key": RAPIDAPI_KEY, "X-RapidAPI-Host": "aerodatabox.p.rapidapi.com"}
    else:
        raise LookupError_("Set API_MARKET_KEY or RAPIDAPI_KEY in .env (see README).")
    url = f"{base}/flights/number/{number}"
    if date:
        url += f"/{date}"
    r = requests.get(
        url,
        params={"withAircraftImage": "false", "withLocation": "false", "withFlightPlan": "false"},
        headers=headers,
        timeout=TIMEOUT,
    )
    if r.status_code == 204 or not r.text.strip():
        raise LookupError_(f"No flight found for {number}.")
    provider = "API.market" if API_MARKET_KEY else "RapidAPI"
    if r.status_code in (400, 401, 403):
        raise LookupError_(
            f"{provider} rejected the request ({r.status_code}). Check that the key in .env is a "
            f"{provider} key and that you're subscribed to AeroDataBox. Details: {r.text[:200]}")
    r.raise_for_status()
    flights = r.json()
    if isinstance(flights, dict):
        flights = [flights]

    now = datetime.now(timezone.utc)
    best_time = None
    best_flight = None
    for flight in flights:
        dep = flight.get("departure", {})
        t = _parse_time(dep.get("revisedTime")) or _parse_time(dep.get("scheduledTime"))
        if t is not None and t > now and (best_time is None or t < best_time):
            best_time = t
            best_flight = flight
    if best_time is None or best_flight is None:
        raise LookupError_(f"No upcoming departure found for {number}.")

    t, f = best_time, best_flight
    dep, arr = f.get("departure", {}), f.get("arrival", {})
    dep_ap, arr_ap = dep.get("airport", {}), arr.get("airport", {})
    scheduled = _parse_time(dep.get("scheduledTime"))
    return {
        "number": number,
        "airline": (f.get("airline") or {}).get("name", ""),
        "status": f.get("status", ""),
        "departure": t,
        "scheduled": scheduled,
        "delay_minutes": round((t - scheduled).total_seconds() / 60) if scheduled else 0,
        "airport_iata": dep_ap.get("iata", ""),
        "airport_name": dep_ap.get("name") or dep_ap.get("shortName", ""),
        "airport_lat": (dep_ap.get("location") or {}).get("lat"),
        "airport_lon": (dep_ap.get("location") or {}).get("lon"),
        "terminal": dep.get("terminal", ""),
        "gate": dep.get("gate", ""),
        "destination": arr_ap.get("name") or arr_ap.get("iata", ""),
        "international": bool(dep_ap.get("countryCode") and arr_ap.get("countryCode")
                              and dep_ap["countryCode"] != arr_ap["countryCode"]),
    }


# ---------------- traffic ----------------

def _waypoint(place):
    if isinstance(place, tuple):
        return {"location": {"latLng": {"latitude": place[0], "longitude": place[1]}}}
    return {"address": place}


def drive_minutes(origin, dest, leave_at):
    """origin / dest: (lat, lon) tuple or an address string. Returns minutes or None."""
    if not GOOGLE_MAPS_KEY:
        return None
    body = {
        "origin": _waypoint(origin),
        "destination": _waypoint(dest),
        "travelMode": "DRIVE",
        "routingPreference": "TRAFFIC_AWARE_OPTIMAL",
    }
    # departureTime must be in the future; if not, Google uses "now".
    if leave_at > datetime.now(timezone.utc):
        body["departureTime"] = leave_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        r = requests.post(
            "https://routes.googleapis.com/directions/v2:computeRoutes",
            json=body,
            headers={"X-Goog-Api-Key": GOOGLE_MAPS_KEY, "X-Goog-FieldMask": "routes.duration"},
            timeout=TIMEOUT,
        )
        r.raise_for_status()
        seconds = int(r.json()["routes"][0]["duration"].rstrip("s"))
        return seconds / 60
    except Exception as e:  # traffic is nice-to-have; fall back to the model
        print("Routes API failed:", e)
        return None


# ---------------- security (Boston Logan only) ----------------

# Zensors checkpoint ids, read from the Massport widget.
BOS_CHECKPOINTS = {
    "A": [("Checkpoint 1", "t6CQ1P0Y3"), ("Checkpoint 2 (PreCheck)", "tKK3PDVP9")],
    "B_LOW": [("Checkpoint 3", "tXT4B8KMX")],   # gates B1-22
    "B_HIGH": [("Checkpoint 4", "tF1JP9828")],  # gates B23-40
    "C": [("Checkpoint 5", "tSGV88H0D")],
    "E": [("Checkpoint 6", "tWEBCSW2Q"), ("Checkpoint 7", "tCLRGFHM9")],
}
BOS_WALK = {"A": 10, "B_LOW": 8, "B_HIGH": 8, "C": 10, "E": 12}


def bos_area(terminal, gate):
    t = (terminal or "").upper().replace("TERMINAL", "").strip()
    g = (gate or "").upper().strip()
    letter = (t[:1] or g[:1])
    if letter == "B":
        num = re.findall(r"\d+", g)
        return "B_HIGH" if num and int(num[0]) >= 23 else "B_LOW"
    return letter if letter in BOS_CHECKPOINTS else None


def zensors_wait(journey_id):
    url = "https://embed.zensors.live/api/embeddable-widget/trpc/waitTimeExplorer.update"
    payload = '{"0":{"journey":"%s","slug":"tSTQVPRW1","domainSlug":"BOS","token":"%s"}}' % (
        journey_id, ZENSORS_TOKEN)
    r = requests.get(url, params={"batch": "1", "input": payload}, timeout=TIMEOUT)
    r.raise_for_status()
    paths = r.json()[0]["result"]["data"]["paths"]
    out = {}
    for key, p in paths.items():
        if p.get("open") and p.get("waitTime"):
            out[key] = p["waitTime"]["value"]
    return out  # e.g. {"precheck": 8.4, "standard": 7.5}


def bos_security_wait(terminal, gate, lane):
    """Returns (minutes, checkpoint_name) or (None, None)."""
    area = bos_area(terminal, gate)
    if not area:
        return None, None
    want = "standard" if lane == "standard" else "precheck"
    best = (None, None)
    for name, jid in BOS_CHECKPOINTS[area]:
        try:
            waits = zensors_wait(jid)
        except Exception as e:
            print("Zensors failed:", e)
            continue
        w = waits.get(want)
        if w is not None and (best[0] is None or w < best[0]):
            best = (w * (0.8 if lane == "clear" else 1.0), name)
    return best