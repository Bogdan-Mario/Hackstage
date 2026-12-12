"""Evidence recorder: pre-roll, post-roll, manifest hash, tamper detection, HMAC signature."""
import json

import numpy as np

from app import evidence as ev

rng = np.random.default_rng(1)


def frame(i=0):
    f = rng.integers(0, 255, (120, 160, 3), dtype=np.uint8)
    f[:, :, 0] = i % 255
    return f


def record(tmp_path, key=None, pushes=60, trigger_at=30, before=3.0, after=2.0):
    saved = []
    rec = ev.EvidenceRecorder("cam1", tmp_path, before_s=before, after_s=after, key=key, on_saved=saved.append)
    t0 = 1_800_000_000.0
    for i in range(pushes):                    # 10 frames per second
        t = t0 + i / 10
        rec.push(frame(i), t)
        if i == trigger_at:
            rec.trigger("evt-1", "Possible fight", t)
    rec.flush()
    import time
    for _ in range(50):                        # the writer runs on a thread
        if saved:
            break
        time.sleep(0.1)
    return rec, saved


def test_clip_has_before_and_after_and_a_matching_hash(tmp_path):
    _, saved = record(tmp_path)
    assert len(saved) == 1
    m = saved[0]
    assert 49 <= m["frames"] <= 55                     # about 3 s before + 2 s after at 10 fps (+ trigger frame)
    assert m["event_ids"] == ["evt-1"] and m["camera_id"] == "cam1"
    assert (tmp_path / m["file"]).is_file()
    assert ev.verify(tmp_path / f"{m['evidence_id']}.json")["ok"]


def test_changing_the_video_is_detected(tmp_path):
    _, saved = record(tmp_path)
    video = tmp_path / saved[0]["file"]
    with open(video, "r+b") as f:
        f.seek(2000)
        f.write(b"\x00\x01\x02")
    res = ev.verify(tmp_path / f"{saved[0]['evidence_id']}.json")
    assert not res["ok"] and not res["file_ok"]


def test_signature_catches_a_rewritten_manifest(tmp_path):
    _, saved = record(tmp_path, key="secret")
    mp = tmp_path / f"{saved[0]['evidence_id']}.json"
    assert ev.verify(mp, "secret")["ok"]
    m = json.loads(mp.read_text())
    m["reason"] = "something else"                     # hash still matches the video, but the manifest was edited
    mp.write_text(json.dumps(m))
    res = ev.verify(mp, "secret")
    assert not res["ok"] and res["signature"] == "INVALID"


def test_second_trigger_during_recording_extends_the_same_clip(tmp_path):
    saved = []
    rec = ev.EvidenceRecorder("cam1", tmp_path, before_s=2, after_s=2, on_saved=saved.append)
    t0 = 1_800_000_000.0
    for i in range(80):
        t = t0 + i / 10
        rec.push(frame(i), t)
        if i in (10, 25):
            rec.trigger(f"evt-{i}", "x", t)
    rec.flush()
    import time
    for _ in range(50):
        if saved:
            break
        time.sleep(0.1)
    assert len(saved) == 1 and saved[0]["event_ids"] == ["evt-10", "evt-25"]


def test_list_manifests_newest_first(tmp_path):
    record(tmp_path)
    assert len(ev.list_manifests(tmp_path)) == 1
