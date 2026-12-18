"""Strict validation for board-approved learning thresholds."""
from __future__ import annotations

from pathlib import Path

from governedgraph.common.config import DATA_DIR
from governedgraph.common.io import load_json


def load_validated_thresholds(path: Path | None = None) -> dict:
    thresholds = load_json(path or DATA_DIR / "fairness" / "thresholds_v1.json")
    required = (
        "swap_confidence", "safety_floor_fraction", "safety_z",
        "safety_min_interactions_per_arm", "cohort_ci_z",
        "segment_warning_gap_pts", "segment_warning_z", "segment_min_interactions",
    )
    for key in required:
        if key not in thresholds:
            raise ValueError(f"missing threshold: {key}")
    if not (0.5 <= thresholds["swap_confidence"] < 1):
        raise ValueError("swap_confidence out of range")
    if not (0 < thresholds["safety_floor_fraction"] <= 1):
        raise ValueError("safety_floor_fraction out of range")
    for key in ("safety_z", "cohort_ci_z", "segment_warning_z"):
        if thresholds[key] <= 0:
            raise ValueError(f"{key} out of range")
    if thresholds["segment_warning_gap_pts"] <= 0:
        raise ValueError("segment_warning_gap_pts out of range")
    for key in ("safety_min_interactions_per_arm", "segment_min_interactions"):
        if thresholds[key] < 1:
            raise ValueError(f"{key} out of range")
    return thresholds
