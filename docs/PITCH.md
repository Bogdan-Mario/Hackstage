# Pitch: Beach Please! / V.A.L.I. – Vision AI for Live Intervention (first draft, 3 minutes)

New file, supersedes nothing. Linked from DEMO.md. Edit freely, this is a draft for the team.

## One line
**A festival safety console that helps staff find the right person fast, and only ever looks for people who asked to be found.**

## The problem (20 s)
Festivals lose children and friends, and incidents are found late. Staff cannot watch every camera, and a system that
"recognises everyone" is a privacy disaster. Guests are not part of the safety system at all, even though they see
problems first.

## Our answer: three layers, one rule (30 s)
1. **Find** (faces, opt-in only): a watchlist of enrolled missing persons and persons of interest. Faces that do not
   match are never stored, and a human confirms every alert.
2. **Notice** (no faces at all): falls, someone lying still, panic, bags left alone, restricted areas, tailgating,
   covered cameras, crowded zones and long queues. Counts and shapes only, no identity.
3. **Reach** (phones): staff get serious alerts and can act from the phone, guests report a problem with a QR code,
   friends find each other by pinging.

**The rule:** nothing happens without a person deciding, and no screen shows more about a person than it needs.

## Live demo (90 s), in this order
1. Live tab: six cameras, the heightened-watch badge on the crowded door. Say: "dense zones get watched more closely".
2. Queues tab: toilet queue goes full, red banner, "steer people to the quiet toilets".
3. Fall on `room-1` appears in Safety events; the **team lead's iPhone buzzes**; tap Acknowledge, then Dispatch medic.
4. Judge scans the QR code, sends "Someone needs a medic" for Main stage; it lands as a guest report. Send it twice: it
   becomes "2 reports", not two alerts.
5. Two phones in one friend group: Ping, the other phone answers "I'm near Beach bar". Say: no GPS, they chose to answer.
6. Close on the Activity log: every action has a name and a time.

## Numbers we can stand behind (say them with the limits)
- Faces, ChokePoint walking clip (real people, real camera): 10 of 10 targets found, 0 false alerts.
- Faces, LFW test: 94% of genuine matches found with 0 false matches (100 people, 64k impostor comparisons).
- Falls, GMDCSA-24: 11 of 16 falls caught, no false alarm on the 2 sleeping clips.
- **Runs on a laptop**: on an Intel Core Ultra the models use the NPU and the built-in GPU. CPU load for the full demo fell from
  1334% to 120% (of 1400%), every camera at 30 fps, a face check takes 24 ms instead of 2.2 s, and it uses ~775 MB of memory.
- One alert card per person per camera until someone decides: the operator sees a short list, not a flood.
- **From alert to intervention**: the nearest free steward is suggested by distance on the site map and gets the job on their
  phone; the handover report measures time to first response and time to close for every event type.
- 196 automated tests run on every change (GitHub Actions, coverage floor 80%), including one that fails the build if the
  no-faces part ever imports a face library. The CPU and Intel images are built, started and checked, and exactly the tested
  image is published.

## Honest limits (say them first, it earns trust)
Crowd footage rarely has usable faces, so face cameras belong at gates and entrances. Bag detection misses
small or overhead bags. Panic thresholds were tuned on one public dataset. Crowd limits and floor sizes are assumptions
until a venue gives real ones. Possible demographic bias and GDPR / EU AI Act review are needed before real use. Kubernetes
files exist but were never run on a cluster (the Docker images are built and tested in CI). Phone alerts were tested on one iPhone.

## Why this is "Beach Please!" (10 s)
Safe fun on a crowded beach festival: find the lost child, help the person who fell, keep the queue at the bar moving.

## Likely questions
- **Is this mass surveillance?** No. Matching is watchlist-only and opt-in, the analytics part cannot import a face model, and a test enforces it.
- **What about wrong matches?** A person confirms every alert, shown side by side with the enrolled photo, with Undo.
- **Can guests spam reports?** Rate limited per phone and overall, fixed categories, no photos or contact data, repeats merge.
- **Can friends stalk each other?** Only the same group, only if the friend chooses to answer, only an area name, a mute switch, deleted after 30 minutes.
- **What is exposed to the internet?** Only the phone pages, through a temporary tunnel; the console answers 404 from outside.
- **Does it scale?** One laptop runs six cameras today, with the NPU and GPU doing the heavy work. The design is per-camera workers;
  the next step is several small edge boxes (the Intel image) feeding one console. A cloud copy was deliberately not done (footage would leave the venue).
- **Why "V.A.L.I."?** Vision AI for Live Intervention: the system sees, a person intervenes.
- **Data licences?** ChokePoint is non-commercial (CC BY-NC), listed with the others in `docs/LICENCES.md`.

## To do before the pitch
- [ ] Rehearse once with a timer; cut step 6 if over 3 minutes.
- [ ] Start the tunnel last, open the new addresses on the phones, test one push, print or show the QR code.
- [ ] Assign who speaks (problem, three layers, demo, limits) and who drives the demo.
- [ ] Decide whether to credit the data authors on a final slide.
- [ ] After the pitch: delete the staff device and stop the tunnel.
