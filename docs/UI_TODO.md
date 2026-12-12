# UI to-do: what the dashboard (`static/index.html`) still needs

> **Status:** sections 1 to 4 are DONE in the dashboard (category tags and filter chips on Safety events, the heightened-watch badge on camera tiles, a Queues tab, zone types on the density cards, and presets for the demo clips that ship with the repo). Section 5 is still open. Kept below as a record of what the API provides.

The backend already sends everything below; the page just does not use it yet. Nothing here needs a backend change.
Try it live: start the demo (see `docs/SETUP.md`), open the **Safety events** tab, and use the simulate button or wait for the demo cameras.

Privacy rule for every new screen: these features count people and boxes only. **No faces, no names, no identities.**
Do not add any wording that implies the system knows who someone is (it cannot tell staff from an intruder).

## 1. Safety events: show the right words and buttons (most important, a few lines)

The tab was written for falls only, so the new event types currently show the wrong text. For example a left bag shows a **"Dispatch medic"** button
and the status words say "Medic sent" and "Person got up".

- `EVT` was a hard-coded two-entry label map. Replace it with the fields every event row already carries:
  `e.title` (heading), `e.meaning` (one sentence under it), `e.dispatch_label` (button text). Fall back to `e.type` if missing.
- The button text was fixed to `'Dispatch medic'`; it now uses `e.dispatch_label`.
- `STATUS_WORDS` (search for it in `static/index.html`): make the words neutral or per type. Suggested: `dispatched: 'Team sent'`, `auto_cleared: 'Cleared by itself'`
  (the note on the event already says why, e.g. "owner came back", "queue got shorter").
- The explanatory sentence on the Safety events tab said "Falls and people lying still": widen it to "Falls, bags, restricted areas, tampering, crowds and queues".
- Show `e.note` on the row. It is a human sentence written by the backend ("4 people waiting at demo toilet queue for 10 s. Open more toilets...").
- The false-alarm reasons list now has more values (`authorised_person`, `owner_nearby`, `camera_work`, `planned_or_drill`). Only offer the ones that make sense
  for the type if you want it tidy; the server accepts any of them.

### Event types and their copy (from `app/analytics/events.py`, `META`)

| `type` | title | button | group |
|---|---|---|---|
| `person_down_still`, `possible_fall` | Person down and not moving / Possible fall | Dispatch medic | medical |
| `unattended_bag` | Bag left alone | Send security | security |
| `restricted_area_entry` | Person in a restricted area | Send security | security |
| `camera_tamper` | Camera covered, blurred or moved | Send security to the camera | security |
| `tailgating_suspected` | Possible tailgating at a door | Send security to the door | security |
| `crowd_panic` | Crowd suddenly running | Send security | crowd |
| `crowd_density_high` | Zone is very crowded | Send stewards | crowd |
| `queue_overload` | Long queue building | Send staff | crowd |

Ideas: a coloured tag per group (medical / security / crowd), and a filter chip row above the list. Event rows may have a snapshot at
`/api/events/{id}/snapshot.jpg` (people in it are already blurred; crowd events show the zone outlined in red). Events without a snapshot are fine.

## 2. "Heightened watch" badge on camera tiles (new)

`GET /api/attention` returns the cameras whose security checks are running more often because a zone there is crowded:

```json
[{"camera": "door-crowd", "level": "raised", "zones": ["demo toilet queue"], "wall_ts": 1797084916.9}]
```

`level` is `raised` (a zone is amber) or `high` (a zone is red). Poll it every 3 s next to the cameras (the page already polls). Suggested: a small badge
on the camera tile, "Heightened watch: toilet queue", amber for `raised`, red for `high`. When the list no longer contains the camera, remove the badge.

## 3. Quietest places panel (new, staff only)

A working but plain page already exists at **`/venues`** (`static/venues.html`). Either link to it from the nav, or rebuild it as a tab in the main page in the house style.
Data: `GET /api/venues`:

```json
[{"type": "toilets",
  "suggestion": "Steer people from demo toilet queue (6) to demo toilet queue B (1).",
  "places": [{"camera": "gate-1", "zone": "demo toilet queue B", "count": 1, "capacity": 4, "level": "quiet", "status": "green"},
             {"camera": "door-crowd", "zone": "demo toilet queue", "count": 6, "capacity": 4, "level": "full", "status": "amber"}]}]
```

`level` is `quiet`, `busy` or `full` (count against the queue limit). `suggestion` is `null` when there is nothing to recommend, so only show the banner when it is set.
Keep it staff-facing: it is advice for stewards and signage. Nothing here goes to guests.

## 4. Crowd density card (small touches)

`GET /api/density` already feeds the "Crowd density" card. New fields on each zone: `zone_type` (`walkway`, `toilets`, `bar`, `food`, ...) and `assumed: true`
for demo zones nobody measured. Show the type next to the zone name, and keep the existing "assumed" note: the floor areas behind the colours are guesses until someone measures on site.

## 5. Optional

- **Door pass button** for the tailgating demo: `POST /api/doors/{camera}/pass` (needs the configure role) simulates "a valid pass was accepted"; tailgating alerts only make sense when passes are fed.
- **Restricted area and door lines** are set in `configs/restricted.yaml` and `configs/doors.yaml`. Drawing them on the video tile would help judges, but is not required.
- **One tab only streams:** the camera streams now detach when you leave the Live monitor tab (browsers allow 6 connections per site and six cameras used them all). Keep that behaviour if you restructure the tabs.
- Roles: `viewer` can look, `operator` can act on events, `admin` can configure. Use the existing `can('...')` checks; do not add new ones without telling the backend.

## How to check your work

1. Start the demo (`docs/SETUP.md`), open http://localhost:8765, press Ctrl+F5.
2. **Safety events** tab: every row should show its own title, its own button and a note. Nothing should say "medic" unless it is a fall.
3. Wait a minute: a queue alert and the heightened-watch badge appear by themselves (demo zones on the `door-crowd` camera).
4. Open `/venues` (or your new panel): one toilet queue should turn full while the other stays quiet, with the "Steer people" banner.
5. Simulate events by hand if you need a specific type: `POST /api/events/simulate` with `{"type": "unattended_bag", "zone_type": "demo"}`.

## 6. Phone pages (standalone, done by backend; the console can link to them)
`static/staff.html` (`/s/<token>`), `static/report.html` (`/report`), `static/phone.html` with find-a-friend (`/m/<token>`) and `static/venues.html` (`/venues`) are self-contained pages. Possible console work: a "Report page" link or QR code, pings shown in the Friend groups tab, a `report_*` icon for guest-report events (they already get the Medical or Security tag).
