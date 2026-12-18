"""Aggregate-only runtime-segment early warnings (B6, B7)."""
from __future__ import annotations

import math
from dataclasses import dataclass

from governedgraph.common.contracts import RequestKey
from governedgraph.learning.ranking_pipeline import StrategyEvidence


@dataclass(frozen=True)
class SegmentWarning:
    journey_state: str
    intent: str
    strategy_id: str
    dimension: str
    segment: str
    interactions: int
    segment_fcr_pct: float
    rest_fcr_pct: float
    gap_pts: float
    z: float

    def to_dict(self) -> dict:
        return {
            "journey_state": self.journey_state,
            "intent": self.intent,
            "strategy_id": self.strategy_id,
            "dimension": self.dimension,
            "segment": self.segment,
            "interactions": self.interactions,
            "segment_fcr_pct": self.segment_fcr_pct,
            "rest_fcr_pct": self.rest_fcr_pct,
            "gap_pts": self.gap_pts,
            "z": self.z,
        }


def run_segment_watch(
    evidence: dict[str, dict[str, StrategyEvidence]],
    thresholds: dict,
) -> list[SegmentWarning]:
    minimum = thresholds["segment_min_interactions"]
    minimum_gap = thresholds["segment_warning_gap_pts"]
    minimum_z = thresholds["segment_warning_z"]
    warnings: list[SegmentWarning] = []

    groups: dict[tuple[str, str, str, str], dict[str, list[int]]] = {}
    for key_id, strategies in evidence.items():
        key = RequestKey(*key_id.split("|"))
        for strategy_id, ev in strategies.items():
            base = (key.journey_state, key.intent, strategy_id, "channel")
            groups.setdefault(base, {}).setdefault(key.channel, [0, 0])
            groups[base][key.channel][0] += ev.interactions
            groups[base][key.channel][1] += ev.resolved
            base = (key.journey_state, key.intent, strategy_id, "accessibility_mode")
            groups.setdefault(base, {}).setdefault(key.accessibility_mode, [0, 0])
            groups[base][key.accessibility_mode][0] += ev.interactions
            groups[base][key.accessibility_mode][1] += ev.resolved

    for (journey_state, intent, strategy_id, dimension), segments in sorted(groups.items()):
        for segment, (n_segment, resolved_segment) in segments.items():
            n_rest = sum(n for value, (n, _) in segments.items() if value != segment)
            resolved_rest = sum(r for value, (_, r) in segments.items() if value != segment)
            if n_segment < minimum or n_rest < minimum:
                continue
            p_segment = resolved_segment / n_segment
            p_rest = resolved_rest / n_rest
            gap = 100 * (p_rest - p_segment)
            pooled = ((resolved_segment + resolved_rest) /
                      (n_segment + n_rest))
            se = math.sqrt(pooled * (1 - pooled) * (1 / n_segment + 1 / n_rest))
            z = (p_rest - p_segment) / se if se else 0.0
            if gap >= minimum_gap and z >= minimum_z:
                warnings.append(SegmentWarning(
                    journey_state=journey_state,
                    intent=intent,
                    strategy_id=strategy_id,
                    dimension=dimension,
                    segment=segment,
                    interactions=n_segment,
                    segment_fcr_pct=round(100 * p_segment, 1),
                    rest_fcr_pct=round(100 * p_rest, 1),
                    gap_pts=round(gap, 1),
                    z=round(z, 2),
                ))
    return warnings


def segment_watch(
    evidence: dict[str, dict[str, StrategyEvidence]],
    thresholds: dict,
) -> list[dict]:
    return [warning.to_dict() for warning in run_segment_watch(evidence, thresholds)]
