"""B10: the graph must beat the control arm (governed RAG + static expert ranking).

Reports graph-vs-control uplift in first-contact resolution and 14-day repeat
contact. If the treatment does not beat the control at the end of the pre-agreed
evaluation window, the kill switch reverts ranking to static; the rest of the
platform keeps running.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass

from governedgraph.common.contracts import _strict
from governedgraph.common.io import canonical_json


@dataclass(frozen=True)
class ArmOutcome:
    interactions: int
    resolved: int
    repeat_contacts: int

    def __post_init__(self):
        if (any(isinstance(n, bool) or not isinstance(n, int)
                for n in (self.interactions, self.resolved, self.repeat_contacts))
                or self.interactions <= 0 or not 0 <= self.resolved <= self.interactions
                or not 0 <= self.repeat_contacts <= self.interactions):
            raise ValueError("invalid evaluation-window aggregate counts")

    @classmethod
    def from_dict(cls, payload: dict) -> "ArmOutcome":
        return _strict(cls, payload)

    @property
    def fcr(self) -> float:
        return self.resolved / self.interactions

    @property
    def repeat_rate(self) -> float:
        return self.repeat_contacts / self.interactions


@dataclass(frozen=True)
class UpliftResult:
    fcr_uplift_pts: float
    repeat_reduction_pts: float
    z_fcr: float
    significant: bool
    window_closed: bool
    decision: str  # continue | keep_learning | kill_switch
    reason: str
    safety_floor_breached: bool


def two_proportion_z(a: ArmOutcome, b: ArmOutcome) -> float:
    p = (a.resolved + b.resolved) / (a.interactions + b.interactions)
    se = math.sqrt(p * (1 - p) * (1 / a.interactions + 1 / b.interactions))
    return (a.fcr - b.fcr) / se if se else 0.0


def evaluate_uplift(
    treatment: ArmOutcome, control: ArmOutcome, window_closed: bool, z_crit: float,
    *,
    safety_floor_fraction: float,
    safety_z: float,
    safety_min_interactions_per_arm: int,
) -> UpliftResult:
    z = two_proportion_z(treatment, control)
    sig = z > z_crit
    safety_floor_breached = False
    if (treatment.interactions >= safety_min_interactions_per_arm
            and control.interactions >= safety_min_interactions_per_arm):
        pt = treatment.fcr
        pc = control.fcr
        d = pt - safety_floor_fraction * pc
        se = math.sqrt(pt * (1 - pt) / treatment.interactions
                       + (safety_floor_fraction ** 2) * pc * (1 - pc) / control.interactions)
        safety_floor_breached = d + safety_z * se < 0
    if safety_floor_breached:
        decision = "kill_switch"
        reason = "safety_floor"
    elif sig:
        decision = "continue"
        reason = "significant_uplift"
    elif window_closed:
        decision = "kill_switch"
        reason = "no_uplift_at_window_close"
    else:
        decision = "keep_learning"
        reason = "window_open"
    return UpliftResult(
        fcr_uplift_pts=round(100 * (treatment.fcr - control.fcr), 2),
        repeat_reduction_pts=round(100 * (control.repeat_rate - treatment.repeat_rate), 2),
        z_fcr=round(z, 3),
        significant=sig,
        window_closed=window_closed,
        decision=decision,
        reason=reason,
        safety_floor_breached=safety_floor_breached,
    )


def evaluate_window(payload: dict, service) -> dict:
    import hashlib
    import re

    if (set(payload) != {"window_id", "window_closed", "treatment", "control", "watermark"}
            or payload["watermark"] != "ILLUSTRATIVE - synthetic data"
            or not isinstance(payload["window_id"], str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", payload["window_id"])
            or not isinstance(payload["window_closed"], bool)):
        raise ValueError("invalid governed evaluation-window contract")
    from governedgraph.learning.ranking_pipeline import load_thresholds
    thresholds = load_thresholds()
    result = evaluate_uplift(
        ArmOutcome.from_dict(payload["treatment"]),
        ArmOutcome.from_dict(payload["control"]),
        payload["window_closed"],
        z_crit=1.96,
        safety_floor_fraction=thresholds["safety_floor_fraction"],
        safety_z=thresholds["safety_z"],
        safety_min_interactions_per_arm=thresholds["safety_min_interactions_per_arm"],
    )
    if result.decision == "kill_switch":
        service.revert_to_static()
    from governedgraph.observability import emit

    emit("graph_uplift", event_id=f"uplift:{payload['window_id']}", window_id=payload["window_id"],
         fcr_uplift_pts=result.fcr_uplift_pts, repeat_reduction_pts=result.repeat_reduction_pts,
         decision=result.decision, reason=result.reason)
    return {"window_id": payload["window_id"], "aggregate_digest": hashlib.sha256(canonical_json(payload)).hexdigest(),
            **asdict(result)}
