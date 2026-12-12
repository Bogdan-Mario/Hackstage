import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("eval_events", Path(__file__).resolve().parents[2] / "scripts" / "eval_events.py")
ev = importlib.util.module_from_spec(spec); spec.loader.exec_module(ev)

LABELS = [{"video": "v1", "start": 10.0, "end": 30.0, "label": "person_down_still", "zone": "walk"},
          {"video": "v1", "start": 100.0, "end": 120.0, "label": "person_down_still", "zone": "walk"}]


def pred(t, cam="v1", zone="walk", typ="person_down_still"):
    return {"camera_id": cam, "zone": zone, "type": typ, "ts_alert": t}


def test_perfect_run():
    m = ev.score(LABELS, [pred(18.0), pred(108.0)], camera_hours=1)
    assert m["recall"] == 1.0 and m["precision"] == 1.0 and m["median_time_to_alert_s"] == 8.0
    assert m["false_alerts_per_camera_hour"] == 0.0


def test_a_missed_label_and_false_alerts_are_counted():
    m = ev.score(LABELS, [pred(18.0), pred(50.0), pred(60.0, zone="other")], camera_hours=1.5)
    assert m["true_positives"] == 1 and m["false_negatives"] == 1 and m["false_positives"] == 2
    assert m["recall"] == 0.5 and m["false_alerts_per_camera_hour"] == 1.33


def test_one_label_matches_only_one_prediction():
    m = ev.score(LABELS[:1], [pred(18.0), pred(20.0)], camera_hours=1)
    assert m["true_positives"] == 1 and m["false_positives"] == 1


def test_wrong_camera_or_type_does_not_match():
    m = ev.score(LABELS[:1], [pred(18.0, cam="v2"), pred(18.0, typ="possible_fall")], camera_hours=1)
    assert m["true_positives"] == 0


def test_csv_loading(tmp_path):
    p = tmp_path / "l.csv"
    p.write_text("video,start_s,end_s,label,zone\nv1,10,30,person_down_still,walk\n", encoding="utf-8")
    assert ev.load_labels(str(p))[0]["end"] == 30.0
