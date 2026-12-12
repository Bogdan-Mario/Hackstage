# Demo script (about 4 minutes)

**Before judges arrive:** `set HS_DEMO=1`, start the server (see README), open http://localhost:8765, type an operator
name top-right. Keep only ONE browser tab open (each tab opens its own video streams). The demo video is 90 s and loops;
the first alert appears after about 20 s.

## 1. The problem (30 s)
Festivals lose people and have incidents. Security can't watch every face on every camera, and a system that
"recognises everyone" is a privacy disaster. We built the opposite: it looks only for people who were deliberately enrolled.

## 2. Enrol (45 s)  - Watchlist tab
- A parent/organiser enrols a missing person (several photos work better); police enrol a person of interest.
- Show: photos become face embeddings plus one small reference thumbnail (kept only while the person is on the list and used for the side-by-side check); the action lands in the Activity log.

## 3. Live detection (60 s)  - main screen
- Gate camera feed: every face gets a thin green box, matched people get a coloured box + name + score. The header shows "faces checked · 0 bystanders stored" climbing live.
- Show the **Cases** tab: one card per person with "last seen 2 min ago on gate-1".
- Alert appears with a snapshot, camera, time, score and case ID. Point out it needed several consistent
  sightings (no one-frame flukes) and a 30 s cooldown per person per camera.

## 4. Human in the loop (45 s)
- The alert card puts the camera photo next to the watchlist photo with a plain-language strength label (Strong / Likely / Possible match).
- Operator presses **Same person** or **Not them** (an **Undo** button appears for 9 s). Show the **Activity log** tab recording who did what.
- New alerts never jump under the cursor: while you are working in the list they wait behind a "N new alerts" bar.
- Nothing happens automatically: a person always decides.

## 4b. Find a lost person (45 s)  - "Find a person" tab
- Upload 2-3 photos of a missing person (e.g. the MISSING-01 reference photos in `data/demo/watchlist/missing/MISSING-01/`),
  choose `synthetic_gate.mp4`, press Search. About 40 s later: one sighting at 00:46-00:51, last seen 00:51.
- Press **Watch** to jump to that moment. Say: security gets "last seen at gate 1, 51 s into the recording" instead of
  scrubbing hours of video. (Real run: person truly appears 45.4-52.0 s; found 46.0-51.2 s, no false sightings.)

## 5. Honest numbers (45 s)
- LFW test, 100 people / 64k impostor comparisons: **94% of genuine matches found at 0.50, 0 false matches**.
- Synthetic gate video: **5 of 6 targets found, 0 false alerts among 45 bystanders**, ~0.6 s after appearing.
- The miss is a hard photo (score 0.29): why we use several photos and human review.
- Limits: synthetic faces, real footage is harder, possible demographic bias, real crowd video rarely has usable faces -
  so cameras belong at **entrances and gates**.

## 6. Privacy by design (30 s)
Watchlist-only matching · non-matching faces never stored · snapshots auto-deleted after 24 h · audit log ·
optional access token · legal review (GDPR / EU AI Act) needed before real deployment.

## If something breaks
- Feeds black / page frozen: close extra tabs, reload one tab. Two cameras at once is heavy on a weak laptop; remove one.
- No alerts: wait for the video to reach 20 s, or check the Watchlist tab has 6 people.
- Port 8000 is taken on this machine: always use 8765.

## 7. Phones and crowd rules (about 90 s, optional)
- **Queues tab**: three demo queues (bar, toilets, food) go quiet, busy, full; a red banner and "steer people from X to Y".
- **Staff phone**: a serious event (fall on `room-1`) buzzes the team lead's iPhone; open it, tap **Acknowledge** / **Dispatch medic**. Say: the console comes first, the phone only gets what nobody took, and never a face.
- **Report a problem**: scan the QR code, send "Someone needs a medic" for Main stage; it appears as "Medical help requested (guest report)" and a second report becomes "2 reports".
- **Find a friend**: two phones of the same group; Ping, the other phone buzzes and answers "I'm near Beach bar". Say: nobody is tracked, the friend decides, only an area name is shared.
- Before the demo: start the tunnel, open the new addresses on the phones (the address changes on every tunnel start), delete the staff device afterwards.

The 3-minute pitch, honest limits and likely questions are in `docs/PITCH.md`.
