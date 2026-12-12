"""Create demo friend groups from the ChokePoint people, through the running server's API.

usage: seed_groups.py [server=http://localhost:8765] [id_dir=data/chokepoint/id]

Each group gets 2 people who are on the watchlist (so they can "go missing" in the demo) and 2 friends who are not.
Members are shown as "Guest 0003" (dataset id), never with invented real-sounding names. Re-running replaces all groups.
"""
import base64
import json
import sys
import urllib.request
from pathlib import Path

SERVER = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8765").rstrip("/")
ID_DIR = Path(sys.argv[2] if len(sys.argv) > 2 else "data/chokepoint/id")
GROUPS = ["Sunset Squad", "Wave Riders", "Sandcastle Club", "Tide Pool Gang", "Flip-Flop Friends", "Coconut Crew", "Salty Hair Club"]


def call(method, path, body=None):
    req = urllib.request.Request(SERVER + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"content-type": "application/json", "x-operator": "seed-script"})
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read() or b"null")


def member(guest_id, person_id=None):
    photo = (ID_DIR / f"ID{guest_id}.jpg").read_bytes()
    return {"name": f"Guest {guest_id}", "person_id": person_id, "photo_b64": base64.b64encode(photo).decode()}


def main():
    watch = {p["name"].removeprefix("ID"): p["id"] for p in call("GET", "/api/persons") if p["category"] == "missing"}
    everyone = sorted({p.stem.removeprefix("ID").split("_")[0] for p in ID_DIR.glob("ID*.jpg")})
    friends = [i for i in everyone if i not in watch]
    on_list = sorted(watch)
    for g in call("GET", "/api/groups"):
        call("DELETE", f"/api/groups/{g['id']}")
    for n, name in enumerate(GROUPS):
        mine = on_list[2 * n:2 * n + 2]
        pals = friends[2 * n:2 * n + 2]
        if not mine:  # every "missing" person already has a group
            break
        call("POST", "/api/groups", {"name": name, "members": [member(i, watch[i]) for i in mine] + [member(i) for i in pals]})
        print(f"{name}: on watchlist {mine}, friends {pals}")


if __name__ == "__main__":
    main()
