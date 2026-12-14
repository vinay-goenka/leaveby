"""Tests with the network mocked out: python -m pytest -q"""
from datetime import datetime, timedelta, timezone
from unittest import mock

import app as app_module
import planner
import sources

EST = timezone(timedelta(hours=-5))
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=EST)


def fake_flight(*a, **k):
    return {"number": "B61234", "airline": "JetBlue", "status": "Expected",
            "departure": datetime(2026, 12, 9, 18, 30, tzinfo=EST),
            "scheduled": datetime(2026, 12, 9, 18, 15, tzinfo=EST), "delay_minutes": 15,
            "airport_iata": "BOS", "airport_name": "Boston Logan", "airport_lat": 42.36, "airport_lon": -71.0,
            "terminal": "C", "gate": "C21", "destination": "Orlando", "international": False}


def test_plan_basic():
    trip = {"departure": datetime(2026, 12, 9, 18, 30, tzinfo=EST), "international": False,
            "boarding_minutes": 40, "walk_minutes": 10}
    prefs = {"bags": False, "online_checkin": True, "lane": "standard", "lounge": 30,
             "gate_buffer": 10, "risk": "balanced", "mode": "drive"}
    live = {"travel": lambda t: 25.0, "security_now": None, "now": NOW}
    r = planner.plan(trip, prefs, live)
    leave = datetime.fromisoformat(r["leave_by"])
    boarding = datetime.fromisoformat(r["boarding"])
    assert boarding == datetime(2026, 12, 9, 17, 50, tzinfo=EST)
    assert leave < boarding - timedelta(minutes=25 + 30 + 10 + 10)  # at least travel+lounge+walk+gate
    assert 70 < r["door_to_gate_minutes"] < 180
    # timeline adds up to boarding
    assert datetime.fromisoformat(r["timeline"][-1]["end"]) - boarding < timedelta(minutes=1)


def test_what_if_late():
    trip = {"departure": datetime(2026, 12, 9, 18, 30, tzinfo=EST), "international": False,
            "boarding_minutes": 40, "walk_minutes": 10}
    prefs = {"bags": False, "online_checkin": True, "lane": "standard", "lounge": 30,
             "gate_buffer": 10, "risk": "balanced", "mode": "drive"}
    live = {"travel": lambda t: 25.0, "security_now": None, "now": NOW}
    late = planner.what_if(datetime(2026, 12, 9, 17, 20, tzinfo=EST), trip, prefs, live)
    early = planner.what_if(datetime(2026, 12, 9, 15, 0, tzinfo=EST), trip, prefs, live)
    assert late["verdict"].startswith("You could miss")
    assert early["verdict"] == "Comfortable" and early["lounge_minutes"] > 60


def test_bos_area():
    assert sources.bos_area("B", "B30") == "B_HIGH"
    assert sources.bos_area("B", "B5") == "B_LOW"
    assert sources.bos_area("", "E7") == "E"
    assert sources.bos_area("C", "") == "C"


def test_api_endpoint():
    client = app_module.app.test_client()
    with mock.patch.object(sources, "lookup_flight", fake_flight), \
         mock.patch.object(sources, "drive_minutes", return_value=22.0), \
         mock.patch.object(sources, "bos_security_wait", return_value=(12.0, "Checkpoint 5")):
        r = client.post("/api/plan", json={"flight": "B6 1234", "lat": 42.34, "lon": -71.09,
                                           "lounge": 30, "leave_at": "16:00"})
    d = r.get_json()
    assert r.status_code == 200, d
    assert d["flight"]["gate"] == "C21"
    assert "what_if" in d and d["timeline"][0]["source"] == "live traffic"
