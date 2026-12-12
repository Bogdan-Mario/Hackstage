"""Alert photos load for any alert, not only the newest 500 (they used to 404 beyond that)."""
import time

import cv2, numpy as np
from fastapi.testclient import TestClient

import app.api as api
from app.config import Config
from app.service import Hub


class FakeEngine:
    def analyze(self, frame):
        return []


def test_old_alert_snapshot_still_loads(tmp_path):
    hub = Hub(Config(db_path=str(tmp_path / "t.db"), snapshot_dir=str(tmp_path / "s")), engine=FakeEngine())
    api.app.state.hub = hub
    p = tmp_path / "a.jpg"; cv2.imwrite(str(p), np.full((20, 20, 3), 90, np.uint8))
    first = None
    for i in range(520):                                  # more than the old 500-row lookup could see
        a = {"id": f"al{i}", "ts": time.time() - 600 + i * 0.01, "camera": "c", "person_id": "p", "name": "n", "category": "missing", "case_id": "x",
             "score": 0.6, "confidence": 0.6, "status": "pending", "snapshot": str(p), "reviewed_by": None, "reviewed_ts": None}
        hub.db._q("INSERT INTO alerts(id,ts,camera,person_id,name,category,case_id,score,confidence,status,snapshot) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                  tuple(a[k] for k in ("id", "ts", "camera", "person_id", "name", "category", "case_id", "score", "confidence", "status", "snapshot")))
    with TestClient(api.app) as c:
        r = c.get("/api/alerts/al0/snapshot.jpg")          # the oldest of 520
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
        assert c.get("/api/alerts/nope/snapshot.jpg").status_code == 404
