# Decisions

## D1. Two separate systems in one repo
The face-recognition missing-person system (app/engine, matcher, pipeline, friend groups) is kept as it was. The
design PDF (FestivalWatch) forbids face recognition, so its features (falls, crowd density, operator queue) live in
`app/analytics/` and may never import a face model. `tests/analytics/test_no_faces.py` fails the build if they do.
Open question for the team: whether the pitch presents them as two modules, or only one of them.

## D2. Pose-based, rule-driven fall detection
A per-track state machine on COCO-17 keypoints (upright / sitting / down / carried), thresholds in
`configs/analytics.yaml`. Chosen over a trained fall classifier: explainable, tunable per zone type, no training data
needed for the false-positive cases (sitting, crowd surfing, crouching). Tested on synthetic keypoints only so far.

## D3. Pose model: RTMPose-s via rtmlib (chosen, downloaded with the user's OK)
Needs explicit permission (download). Candidates must be permissively licensed (RTMPose / MoveNet via ONNX). AGPL
(Ultralytics YOLO) and non-commercial datasets are not adopted without asking.

## D4. Density needs calibration
Without 4+ ground points a zone shows a count and status "uncalibrated". Thresholds (amber 3, red 4.5 people/m2)
are placeholders to confirm with the organiser.

## D5. Humans decide
Nothing dispatches by itself. Dispatch sends text only (no image, no identity) to HS_DISPATCH_WEBHOOK if configured.
Roles come from environment tokens (HS_TOKEN_VIEWER / OPERATOR / ADMIN); with none set, the local demo is admin.

## D6. Not done yet (honest list)
Real-video fall recall numbers, density-map model for dense crowds, face blur in stored clips, clip recording,
1-hour RTSP soak test, MediaMTX (ffmpeg listener planned instead), M4 features (only on request).

## D7. Phones get text only, and never a face match
Staff pushes carry type, place, time and a link; no image, no identity. Face matches stay on the console because a raw match is unconfirmed and a wrong one would leak a location. Spam limits: console first (30 s), a cooldown per camera and type (2 min), a cap of 5 per 10 min with one "more alerts" summary.

## D8. A public tunnel exposes only the phone pages
The console has no login in demo mode, so a guard in `app/api.py` answers 404 to any request that came through the tunnel except the phone pages. Hosting the whole system in the cloud was rejected for now: real camera footage would leave the venue and the demo gains nothing from it.

## D9. Guest reports are untrusted input
Fixed categories and zones, a short note, no photo or contact data, a rate limit per phone and overall, a honeypot field, repeats merged into one event with a count, and every report labelled "guest report, not seen by a camera".

## D10. Friend ping is consent-based
The friend decides per request, the answer is an area name from a fixed list (never GPS), same group only, a cooldown per pair and a cap per person, a mute switch, and the data is deleted after 30 minutes. Pinging people to see where they are without asking was rejected as stalking-prone.

## D11. Crowd rules use the existing density zones
Dense zones raise the analysis rate, queue limits are per zone type, and the "quiet places" tip is for staff only. Limits and floor areas are assumptions until the venue provides real ones.
