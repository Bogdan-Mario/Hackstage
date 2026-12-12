"""Load and validate configs/analytics.yaml. All thresholds live there; code has no magic numbers."""
from __future__ import annotations

import os
from pathlib import Path

import yaml

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "configs" / "analytics.yaml"
_REQUIRED = {
    "zone_types": ("analysed", "lying_normal", "down_still_s"),
    "fall": ("fall_window_s", "confirm_s", "horizontal_torso_deg", "sitting_leg_ratio", "down_max_leg_ratio", "collapse_ratio", "collapse_aspect", "ref_height_window_s", "down_hold_s",
             "still_speed", "carried_speed", "carried_above_ratio", "min_keypoint_conf", "smoothing_s", "recover_s",
             "lost_track_s", "bystander_radius", "bystander_min", "dedupe_s"),
    "density": ("update_s", "smooth_s", "confirm_readings", "amber_per_m2", "red_per_m2", "hysteresis_per_m2",
                "trend_window_s"),
    "friend_ping": ("pair_cooldown_s", "person_max", "person_window_s", "expire_s"),
    "reports": ("per_person_max", "per_person_window_s", "global_max", "merge_window_s", "note_max", "categories", "zones"),
    "phone_alerts": ("console_first_s", "cooldown_s", "cap_count", "cap_window_s", "max_age_s", "tiers"),
    "crowd": ("watch_hold_s", "watch_boost", "dense_confirm_s", "recover_s", "queue_alert_s", "queue_types"),
    "bags": ("unattended_s", "min_score", "still_ratio", "attended_radius_heights", "attend_grace_s", "near_gap_s", "return_s", "lost_s",
             "analysis_fps"),
    "intrusion": ("dwell_s", "leave_s", "min_score", "lost_s", "analysis_fps"),
    "tamper": ("analysis_fps", "confirm_s", "recover_s", "candidate_gap_s", "baseline_alpha", "ref_refresh_s", "covered_lap_ratio",
               "covered_std_ratio", "covered_dark_ratio", "defocused_rel_ratio", "moved_shift_ratio", "moved_angle_deg"),
    "panic": ("analysis_fps", "work_width", "pixel_motion_px", "fast_s", "slow_s", "ratio", "speed_floor", "min_moving_share",
              "min_calm_share", "confirm_s", "calm_ratio", "recover_s", "cut_diff"),
    "tailgate": ("analysis_fps", "window_s", "pass_window_s", "cooldown_s", "min_score", "lost_s"),
    "evidence": ("fps", "analysis_every", "before_s", "after_s", "max_width", "burn_in"),
    "violence": ("analysis_fps", "near_ratio", "strike_speed", "toward_cos", "speed_window_s", "min_keypoint_conf", "window_s", "min_hits", "cooldown_s", "vigor_near_ratio", "energy_speed", "energy_window_s", "energy_hits"),
    "weapon": ("analysis_fps", "min_score", "confirm_s", "lost_s", "cooldown_s", "need_person"),
    "alerts": ("duplicate_suppress_s", "camera_offline_s", "retention_hours", "clip_before_s", "clip_after_s"),
}


def load_config(path: str | Path | None = None) -> dict:
    """Read the YAML (HS_ANALYTICS_CONFIG overrides the default path) and fail early on a missing setting."""
    p = Path(path or os.environ.get("HS_ANALYTICS_CONFIG") or DEFAULT_PATH)
    cfg = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    for section, keys in _REQUIRED.items():
        if section not in cfg:
            raise ValueError(f"{p.name}: missing section '{section}'")
        entries = cfg[section].values() if section == "zone_types" else [cfg[section]]
        for entry in entries:
            for k in keys:
                if k not in entry:
                    raise ValueError(f"{p.name}: '{section}' is missing '{k}'")
    return cfg


def zone_rule(cfg: dict, zone_type: str) -> dict:
    try:
        return cfg["zone_types"][zone_type]
    except KeyError:
        raise ValueError(f"unknown zone type '{zone_type}'; expected one of {sorted(cfg['zone_types'])}")
