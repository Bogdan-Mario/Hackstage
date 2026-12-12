"""First-start seeding for containers (Docker and Kubernetes). Safe to run on every start.

The image carries the demo data read-only in /opt/seed/data. The live data folder (a volume, so alerts and the database
survive restarts) starts empty, so this script copies the seed in once and prepares the demo database:
  - data files: copied only if the volume has no `.seeded` marker;
  - database: HS_DB is created from data/demo_seed.db if missing. That file was saved on Windows, so the snapshot paths
    use backslashes; they are rewritten to forward slashes here so the images load on Linux.

usage: python scripts/docker_seed.py [seed_dir=/opt/seed/data] [data_dir=/app/data]
"""
import os
import shutil
import sqlite3
import sys
from pathlib import Path

SEED = Path(sys.argv[1] if len(sys.argv) > 1 else "/opt/seed/data")
DATA = Path(sys.argv[2] if len(sys.argv) > 2 else "/app/data")
DB = Path(os.environ.get("HS_DB", str(DATA / "demo.db")))


def seed_files() -> None:
    marker = DATA / ".seeded"
    if marker.exists() or not SEED.is_dir():
        return
    DATA.mkdir(parents=True, exist_ok=True)
    shutil.copytree(SEED, DATA, dirs_exist_ok=True)
    marker.write_text("seeded from the image\n")
    print(f"seeded {DATA} from {SEED}", flush=True)


def seed_db() -> None:
    src = DATA / "demo_seed.db"
    if DB.exists() or not src.exists():
        return
    DB.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, DB)
    con = sqlite3.connect(DB)
    for table in ("alerts", "events"):
        con.execute(f"UPDATE {table} SET snapshot = REPLACE(snapshot, char(92), '/') WHERE snapshot IS NOT NULL")
    con.commit()
    con.close()
    print(f"created {DB} from demo_seed.db", flush=True)


if __name__ == "__main__":
    seed_files()
    seed_db()
