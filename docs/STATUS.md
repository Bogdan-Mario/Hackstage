# V.A.L.I. – status

Short and current. The README has the full picture; `TODO.md` lists what is decided but not built.

## Works
- **Face system:** watchlist matching at gates and entrances (InsightFace), one alert card per person per camera until a
  person decides, footage search, cases, ID-card check, friend groups told only after a human confirms.
- **Safety analytics (no faces):** falls, crowd density with heightened watch, queues, unattended bags, restricted areas,
  tailgating, camera tamper, sudden dispersal, guest problem reports, staff phone alerts and actions, find-a-friend pings.
- **Intervention:** a last-seen trail per case on the site map, dispatch to the nearest free steward's phone
  (posts and availability set on the phone, "On my way"), and a printable shift handover report with response times.
- **Runs on a laptop:** Intel NPU and iGPU through OpenVINO (`app/accel.py`), every demo camera at 25–30 fps.
- **Long shifts:** cameras that are missing at start or drop keep retrying, enrolment and searches never freeze the server,
  hourly retention for alerts, events, files and logs, at most two footage searches at once.
- **Images:** CPU and Intel images are built, started and checked in CI and published to
  `ghcr.io/bogdan-mario/hackstage` (`:latest`, `:latest-intel`, `:sha-…`, versions on `v*` tags).

## Known gaps
- Crowd footage rarely has usable faces: face cameras belong at gates.
- Bag detection misses small, overhead or overexposed bags; panic thresholds were tuned on one public dataset; intrusion
  and tailgating have no ground truth; floor areas and queue limits are assumed until a venue gives real ones.
- Kubernetes manifests exist but have not been run on a cluster.
- Phone alerts were tested on one iPhone; a permanent HTTPS address needs a domain (quick tunnels change on every start).
- Possible demographic bias and a GDPR / EU AI Act review are needed before any real use.

## Last verified
- Test suite: see the README (`pytest tests -q`), green in CI on every pull request.
- Published image: `scripts/start.sh docker --pull` healthy in 17 s, 4 cameras at 25–30 fps, ~775 MB.
- Source run: `scripts/start.sh python --bg`, 6 cameras at 25–30 fps with the optional bag and panic clips present.
