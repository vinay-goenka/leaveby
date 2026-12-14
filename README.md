# Door to Gate

Type a flight number. Get the time to leave home.

The app looks up your flight (departure time, delays, terminal, gate), checks live traffic from where you are, reads live security waits at Boston Logan, and works backwards from boarding:

```
leave home → travel (live traffic) → curb → check-in (if bags) → security (live at BOS) → lounge → walk to gate → boarding
```

You can also pick a leave time and see how much airport/lounge time you'd get.

## Setup (about 10 minutes)

1. **Python 3.10+**, then:
   ```bash
   pip install -r requirements.txt
   cp .env.example .env
   ```
2. **Flight data key**: subscribe to **AeroDataBox** (Basic plan) on API.market and put your key in `API_MARKET_KEY`. If you get it from RapidAPI instead, use `RAPIDAPI_KEY`. Keep `withFlightPlan` off, because it doubles the cost of each call.
3. **Traffic key**: in Google Cloud Console, create a project, enable the **Routes API**, and create an API key. Put it in `GOOGLE_MAPS_KEY`. Google gives free monthly credit that personal use won't come close to. If you skip this step, the app uses a rush-hour estimate instead.
4. Run it:
   ```bash
   python app.py
   ```
   Open http://localhost:5000, type something like `B6 1234`, and allow location access.

## Where the numbers come from

| Step | Source | Fallback |
|---|---|---|
| Flight time, terminal, gate, delays | AeroDataBox | — |
| Travel time | Google Routes API, traffic-aware, for the time you'd actually leave | Rush-hour model |
| Security wait (BOS) | Live checkpoint feed behind massport.com's wait-time page (Zensors), matched to your terminal and gate | Time-of-day + season model |
| Security wait (other airports) | Time-of-day + day-of-week + season model | — |
| Check-in / bag drop | Model (bags, online check-in, peak hours) | — |

Live security waits only count when you'd reach security within about 2.5 hours. For a flight tomorrow, today's line says nothing useful, so the app uses the model instead.

## Things to know

- The Massport feed isn't an official public API. It's the endpoint their widget uses, with a public token from the page. If it breaks, open the Massport page, find the `embed.zensors.live` iframe URL, and copy the new `token=` into `ZENSORS_TOKEN` in `.env`. It's fine for a personal project, but ask Massport/Zensors before building anything public on it.
- Boarding is assumed to start 40 min before departure (50 for international), and bag drop to close 45 or 60 min before.
- "How safe to play it" adds padding: **Tight** = typical day, **Balanced** = slower day, **Relaxed** = most bad days.

## Files

- `app.py`: Flask server and the `/api/plan` endpoint
- `sources.py`: flight lookup, traffic, BOS security waits
- `planner.py`: the maths (no network, easy to test)
- `templates/index.html`: the page
- `test_app.py`: tests with the APIs mocked (`python -m pytest -q`)

## Ideas for later

- Deploy on Render or Railway so it works from your phone
- Push a notification 15 min before your leave-by time
- Add more airports with public wait-time feeds
