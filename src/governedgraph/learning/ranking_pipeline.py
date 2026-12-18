"""Plane P2: bounded continuous ranking of already-approved strategies (B5).

P2 runs in scheduled Azure Container Apps Jobs. It reads pseudonymised outcome
aggregates, pins strategies with no or thin evidence, and reorders only
well-evidenced adjacent strategies by bounded confidence swaps. The expert
order remains the baseline and control arm.
"""
from __future__ import annotations

import logging
import math
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from governedgraph.common.config import DATA_DIR
from governedgraph.common.contracts import RequestKey, _strict
from governedgraph.common.io import load_csv, load_json
from governedgraph.strategy_service.catalogue import Catalogue
from governedgraph.strategy_service.snapshot import RankingSnapshot, Signer, sign_snapshot

log = logging.getLogger("governedgraph.learning")


@dataclass(frozen=True)
class StrategyEvidence:
    strategy_id: str
    interactions: int
    resolved: int
    repeat_contacts: int

    def __post_init__(self):
        if (any(isinstance(n, bool) or not isinstance(n, int) for n in
                (self.interactions, self.resolved, self.repeat_contacts))
                or self.interactions < 0 or not 0 <= self.resolved <= self.interactions
                or not 0 <= self.repeat_contacts <= self.interactions):
            raise ValueError("invalid strategy aggregate counts")

    @classmethod
    def from_dict(cls, payload: dict) -> "StrategyEvidence":
        return _strict(cls, payload)

    @property
    def fcr(self) -> float:
        return self.resolved / self.interactions if self.interactions else 0.0


def load_outcome_aggregates(path: Path | None = None, *, catalogue: Catalogue | None = None) -> dict[str, dict[str, StrategyEvidence]]:
    if path is None:
        raise ValueError("P2 must read explicitly supplied governed learning-aggregates")
    rows = load_csv(path)
    catalogue = catalogue or Catalogue.load()
    out: dict[str, dict[str, StrategyEvidence]] = defaultdict(dict)
    seen = set()
    for r in rows:
        allowed = {"request_key", "strategy_id", "strategy_version", "interactions",
                   "resolved_first_contact", "repeat_contact_14d"}
        if set(r) != allowed:
            raise ValueError("runtime-side aggregates have unknown or cohort columns (B7)")
        RequestKey(*r["request_key"].split("|"))
        identity = (r["request_key"], r["strategy_id"], r["strategy_version"])
        if identity in seen:
            raise ValueError("duplicate strategy aggregate")
        seen.add(identity)
        evidence = StrategyEvidence(
            r["strategy_id"], int(r["interactions"]), int(r["resolved_first_contact"]), int(r["repeat_contact_14d"]))
        if not catalogue.is_active(r["strategy_id"], r["strategy_version"]):
            if catalogue.historical(r["strategy_id"], r["strategy_version"]) is None:
                raise ValueError("aggregate references an unapproved strategy version")
            log.info("historical_strategy_aggregate_excluded",
                extra={"strategy_id": r["strategy_id"], "strategy_version": r["strategy_version"]})
            continue
        out[r["request_key"]][r["strategy_id"]] = evidence
    return out


def prior_rate(rank: int) -> float:
    """Legacy pseudo-rate helper; it no longer participates in candidate ordering."""
    return max(0.40, 0.70 - 0.02 * (rank - 1))


def score_strategies(
    prior_order: list[str], evidence: dict[str, StrategyEvidence], min_sample: int, pseudo_count: int
) -> dict[str, float]:
    """Legacy prior scoring helper; it no longer participates in candidate ordering."""
    scores = {}
    for i, sid in enumerate(prior_order):
        p = prior_rate(i + 1)
        ev = evidence.get(sid)
        if ev is None or ev.interactions < min_sample:
            scores[sid] = p  # not enough evidence: stay on the expert prior
        else:
            scores[sid] = (ev.resolved + pseudo_count * p) / (ev.interactions + pseudo_count)
    return scores


def bounded_reorder(previous: list[str], scores: dict[str, float], max_shift: int) -> list[str]:
    """Legacy bounded reorder helper; it no longer participates in candidate ordering."""
    prev_rank = {sid: i for i, sid in enumerate(previous)}
    remaining = list(previous)
    result: list[str] = []
    for pos in range(len(previous)):
        forced = [s for s in remaining if prev_rank[s] + max_shift <= pos]
        if forced:
            pick = min(forced, key=lambda s: prev_rank[s])
        else:
            allowed = [s for s in remaining if prev_rank[s] - max_shift <= pos]
            pick = max(allowed, key=lambda s: (scores.get(s, 0.0), -prev_rank[s]))
        result.append(pick)
        remaining.remove(pick)
    return result


def max_shift(previous: list[str], new: list[str]) -> int:
    return max((abs(previous.index(s) - new.index(s)) for s in new), default=0)


def prob_better(a: StrategyEvidence, b: StrategyEvidence) -> float:
    """P(a posterior FCR > b posterior FCR) under independent normal approximations."""
    def posterior(ev: StrategyEvidence) -> tuple[float, float]:
        alpha = 1 + ev.resolved
        beta = 1 + ev.interactions - ev.resolved
        total = alpha + beta
        mean = alpha / total
        variance = alpha * beta / (total * total * (total + 1))
        return mean, variance

    mu_a, var_a = posterior(a)
    mu_b, var_b = posterior(b)
    variance = var_a + var_b
    z = (mu_a - mu_b) / math.sqrt(variance) if variance else 0.0
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def evidence_gated_reorder(
    previous: list[str],
    evidence: dict[str, StrategyEvidence],
    *,
    min_sample: int,
    max_shift: int,
    swap_confidence: float,
) -> tuple[list[str], list[str]]:
    """Pin thin evidence and bubble only confidence-backed adjacent swaps."""
    candidate = list(previous)
    pinned = [
        sid for sid in previous
        if sid not in evidence or evidence[sid].interactions < min_sample
    ]
    pinned_set = set(pinned)
    original = {sid: index for index, sid in enumerate(previous)}
    while True:
        swapped = False
        for index in range(len(candidate) - 1):
            upper = candidate[index]
            lower = candidate[index + 1]
            if upper in pinned_set or lower in pinned_set:
                continue
            probability = prob_better(evidence[lower], evidence[upper])
            if probability < swap_confidence:
                continue
            if (abs(original[upper] - (index + 1)) > max_shift
                    or abs(original[lower] - index) > max_shift):
                continue
            candidate[index], candidate[index + 1] = lower, upper
            log.info("evidence_gated_swap",
                     extra={"strategy_upper": upper, "strategy_lower": lower, "probability": round(probability, 6)})
            swapped = True
        if not swapped:
            break
    return candidate, pinned


@dataclass
class CandidateRanking:
    request_key: str
    previous: list[str]
    candidate: list[str]
    scores: dict[str, float]
    shift: int
    pinned: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, payload: dict) -> "CandidateRanking":
        return _strict(cls, payload)


def compute_candidates(
    catalogue: Catalogue,
    previous_rankings: dict[str, list[str]],
    evidence: dict[str, dict[str, StrategyEvidence]],
    thresholds: dict,
    *,
    expert_priors: dict | None = None,
) -> list[CandidateRanking]:
    """Evidence-gated adjacent ranking starting from the immutable expert baseline."""
    priors = expert_priors if expert_priors is not None else load_json(DATA_DIR / "catalogue" / "expert_priors_v1.json")
    if not isinstance(priors, dict):
        raise TypeError("approved expert priors must be an object")
    unsupported = set(evidence) - set(previous_rankings)
    if unsupported:
        log.warning("learning_unsupported_contexts", extra={"context_count": len(unsupported)})
    out = []
    for key_id, previous in previous_rankings.items():
        key = RequestKey(*key_id.split("|"))
        approved = {strategy.strategy_id for strategy in catalogue.rankable_for(key)}
        prev = [sid for sid in previous if sid in approved]
        prior_order = priors["rankings"].get(key_id, priors["default"])
        if (len(set(prior_order)) != len(prior_order)
                or not set(prev) <= set(prior_order)
                or any(sid not in approved for sid in prev)):
            raise ValueError(f"{key_id}: expert priors do not cover the approved previous ranking")
        observed = evidence.get(key_id, {})
        candidate, pinned = evidence_gated_reorder(
            prev,
            observed,
            min_sample=thresholds["min_sample_per_strategy"],
            max_shift=thresholds["max_rank_shift_per_cycle"],
            swap_confidence=thresholds["swap_confidence"],
        )
        scores = {}
        for sid in prev:
            ev = observed.get(sid)
            if ev is not None and ev.interactions:
                scores[sid] = round((1 + ev.resolved) / (2 + ev.interactions), 4)
        if set(candidate) != set(prev):
            raise ValueError("ranking may never add or remove strategies (B5)")
        out.append(CandidateRanking(key_id, prev, candidate, scores, max_shift(prev, candidate), pinned))
    return out


def classify_tier(candidates: list[CandidateRanking], thresholds: dict) -> str:
    """Tier 0: auto-publish within bounds. Tier 1: larger move -> Agentic Assurance Committee."""
    worst = max((c.shift for c in candidates), default=0)
    return "tier1" if worst >= thresholds["tier1_rank_shift"] else "tier0"


def build_snapshot(
    catalogue: Catalogue,
    candidates: list[CandidateRanking],
    audit_id: str,
    thresholds: dict,
    signer: Signer,
) -> RankingSnapshot:
    snap = RankingSnapshot(
        snapshot_id=f"snap-{uuid.uuid4().hex[:10]}",
        catalogue_version=catalogue.version,
        threshold_version=thresholds["threshold_version"],
        source_audit_id=audit_id,
        tier=classify_tier(candidates, thresholds),
        rankings={c.request_key: [[s, catalogue.get(s).version] for s in c.candidate] for c in candidates},
    )
    return sign_snapshot(snap, signer)


def load_thresholds(path: Path | None = None) -> dict:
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
