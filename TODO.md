# TODO

Living list of what is decided but not built yet. Newest decisions first. Docs (DEMO.md, PROGRESS.md, README refresh) are done last.

## Phone alerts (BUILT and tested on an iPhone; kept as a record)

Goal for the demo: **one phone only (the team lead's), not the whole staff.** Friends' phone messages already exist and are separate.

### Already done
- `pywebpush` installed and in `requirements.txt`.
- `cloudflared` installed (temporary public HTTPS address, no account). Phones only accept push over HTTPS.
- Push keys created with `scripts/make_vapid.py`, stored as the user environment variables `HS_VAPID_PRIVATE_KEY`, `HS_VAPID_PUBLIC_KEY`, `HS_VAPID_SUBJECT`.
  Never in a file or in git. Open a new terminal after creating them. Changing them makes every phone subscribe again.

### What counts as an alert (agreed policy)
| tier | event types | phone push |
|---|---|---|
| 1 | `person_down_still`, `possible_fall`, `crowd_panic`, `unattended_bag` | immediately |
| 2 | `restricted_area_entry`, `camera_tamper`, `crowd_density_high` | yes, throttled |
| 3 | face matches (watchlist, missing, persons of interest), `queue_overload`, `tailgating_suspected`, cleared updates, simulated events | **never** (dashboard only) |

Face matches never go to a phone: a raw match is unconfirmed and a false one leaks a location.

Anti-spam rules for everything:
- one push per event (the server already merges repeats);
- cooldown: at most one push per camera and event type every 2 minutes (restricted-area alerts fired 20 times in 27 s on the demo footage);
- global cap: 5 pushes in 10 minutes, then one "N more alerts, open the console";
- console first: push only if the event is still `new` after 30 s (nobody at the dashboard took it); the demo can set this to 0;
- content: type, camera, zone, time and a link. No image, no identity (same rule as the dispatch webhook).

### Built (on dev/backend)
1. Settings in `configs/analytics.yaml` (`phone_alerts`: tiers, console-first delay, cooldown, cap, max age), validated at load.
2. Tunnel guard (middleware in `app/api.py`): a request that arrives through Cloudflare (its headers, or a `trycloudflare.com` host) can only reach `/s/<token>`, `/api/s/...` and `/sw.js`; everything else answers 404. Local and LAN use is unchanged.
3. One private link per phone: `POST /api/staff-devices` (configure role) returns `/s/<token>`; the page `static/staff.html` lets the phone allow alerts and lists what it was sent. `DELETE /api/staff-devices/{id}` revokes a link; `POST /api/staff-devices/{id}/test` sends a test push.
4. Sender `app/analytics/phone.py`: polls the event table every 3 s, applies tier, 30 s console-first check, cooldown, cap and the single "more alerts" summary; opt-in with `HS_PHONE_ALERTS=1` (`HS_PHONE_CONSOLE_FIRST_S=0` for a quick demo).
5. Tests: `tests/analytics/test_phone.py` (policy) and `test_phone_api.py` (guard, link, subscribe, key loads).

### Still to do (phones)
- Done since: act-from-phone buttons, `/report` page with QR script, find-a-friend ping (all pushed to main).
- Open: relax the demo cap and cooldown with env vars (not done); friend pings are not shown in the colleague's Friend groups tab; a permanent address needs a free Cloudflare account and a domain.
- **Real phone test over the tunnel** (needs the user's go-ahead to open a public tunnel): start the demo with `HS_PHONE_ALERTS=1` and the VAPID variables, run `cloudflared tunnel --url http://localhost:8765`,
  create the device, open its link on the phone (iPhone: Add to Home Screen first, then open it from there), tap "Allow alerts", press the test push.
- Quick tunnel addresses change every run: a phone must open the new link again (the subscription itself survives, the page address does not).
- Revoke the link and stop the tunnel after the demo.

## Containers and Kubernetes
- Image build and a real cluster run are **not done** (Docker Desktop was off). Steps: start Docker Desktop, `sh scripts/build_image.sh`, enable Kubernetes, `kubectl apply -f k8s/hackstage.yaml`.
- The bag and panic demo cameras are skipped in a container (their clips are not redistributable).

## UI work for the colleagues
See `docs/UI_TODO.md` (event wording and buttons, heightened-watch badge, quietest places panel).

## Known gaps in the detectors
- Bag detection misses small, overhead or overexposed bags (idea: background modelling of static objects).
- Panic thresholds were tuned on the UMN clips themselves; intrusion and tailgating have no ground truth.
- Density floor areas are assumed, not measured; crowd and queue limits need the venue managers.
- Everything runs on one PC; only the face, pose and object models use the GPU.

## Docs, last
DEMO.md, PROGRESS.md, README refresh, `docs/SETUP.md` additions for the crowd rules and phone alerts.
