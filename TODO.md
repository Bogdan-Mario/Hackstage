# TODO

Living list of what is decided but not built yet. Newest decisions first. Docs (DEMO.md, PROGRESS.md, README refresh) are done last.

## Phone alerts (decided, not built)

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

### To build
1. Settings file for the tiers and limits (`configs/analytics.yaml`, new `phone_alerts` section, validated like the others).
2. Public-tunnel safety: the demo has no login by default (everyone is admin). Before starting a tunnel, the public side must serve **only** the phone page, `/sw.js` and the push endpoints; everything else returns "not found" unless the request comes from this PC.
3. A one-phone staff page (private link with a token, like `/m/<token>`) plus its subscription; the subscribing link is created from the server, not shared.
4. The sender: hook into event ingest, apply the tier, cooldown, cap and the 30 s "still new" check; reuse `_webpush` in `app/notify.py`.
5. Test on the real phone over the tunnel (`cloudflared tunnel --url http://localhost:8765`, install the page to the home screen on iPhone for push).
6. Short tests for the policy (tiers, cooldown, cap, still-new check).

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
