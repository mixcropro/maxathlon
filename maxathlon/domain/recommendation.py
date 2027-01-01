"""Recommendations: draft model, deterministic policy validation, and state machine.

Mirrors ``schemas/recommendation.schema.json`` (authoritative). Decisions recorded:
- C5: ``athlete_id`` in a draft is a claim; it must equal the server-derived subject owner.
- C6: confirmation is required by default; a change that only reduces/cancels load may be
  auto-applied only when the athlete opted in, and is still versioned and audited.
- The source of a recommendation can never accept it (e.g. AI cannot accept its own draft).
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from typing import Any

SCHEMA_VERSION = "1.0"
VALIDATOR_VERSION = "recommendation_policy_v1"


class RecType(StrEnum):
    KEEP = "keep_workout"
    MODIFY = "modify_workout"
    REPLACE = "replace_workout"
    MOVE = "move_workout"
    CANCEL = "cancel_workout"
    MODIFY_PLAN = "modify_plan"
    REQUEST_INFO = "request_information"
    SAFETY_STOP = "safety_stop"


class Status(StrEnum):
    DRAFT = "draft"
    POLICY_REJECTED = "policy_rejected"
    PENDING = "pending_confirmation"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    EXPIRED = "expired"
    APPLIED = "applied"
    FAILED = "failed"


class Source(StrEnum):
    ENGINE = "engine"
    HUMAN = "human"
    AI = "ai"


ALLOWED_PATHS = frozenset(
    {
        "/scheduledLocalDate",
        "/scheduledLocalTime",
        "/durationSeconds",
        "/templateId",
        "/workoutVersionId",
        "/status",
        "/notes/athleteVisible",
        "/strength/volumeScale",
        "/targets/intensityScale",
    }
)


@dataclass(frozen=True, slots=True)
class Change:
    op: str  # replace | add | remove
    path: str
    value: Any = None


@dataclass(frozen=True, slots=True)
class Subject:
    type: str  # workout | plan | athlete
    id: str
    expected_version: int


@dataclass(frozen=True, slots=True)
class Alternative:
    summary: str
    tradeoff: str


@dataclass(frozen=True, slots=True)
class RecommendationDraft:
    recommendation_type: RecType
    athlete_id: str
    subject: Subject
    summary: str
    reason_codes: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    changes: tuple[Change, ...]
    uncertainties: tuple[str, ...] = ()
    alternatives: tuple[Alternative, ...] = ()
    assumptions: tuple[str, ...] = ()
    duration_delta_s: int | None = None
    impact_text: str = ""
    requires_confirmation: bool = True
    expires_at: datetime | None = None

    def to_schema(self) -> dict[str, Any]:
        """camelCase JSON matching recommendation.schema.json."""
        doc: dict[str, Any] = {
            "schemaVersion": SCHEMA_VERSION,
            "recommendationType": self.recommendation_type.value,
            "athleteId": self.athlete_id,
            "subject": {
                "type": self.subject.type,
                "id": self.subject.id,
                "expectedVersion": self.subject.expected_version,
            },
            "summary": self.summary,
            "reasonCodes": list(self.reason_codes),
            "evidenceRefs": list(self.evidence_refs),
            "changes": [
                {"op": c.op, "path": c.path, **({"value": c.value} if c.op != "remove" else {})}
                for c in self.changes
            ],
            "uncertainties": list(self.uncertainties),
            "requiresConfirmation": self.requires_confirmation,
        }
        if self.alternatives:
            doc["alternatives"] = [
                {"summary": a.summary, "tradeoff": a.tradeoff} for a in self.alternatives
            ]
        if self.assumptions:
            doc["assumptions"] = list(self.assumptions)
        if self.duration_delta_s is not None or self.impact_text:
            doc["impact"] = {
                "durationDeltaSeconds": self.duration_delta_s,
                "text": self.impact_text,
            }
        if self.expires_at is not None:
            doc["expiresAt"] = self.expires_at.isoformat()
        return doc


# ------------------------------------------------------------------ policy validation


@dataclass(frozen=True, slots=True)
class PolicyContext:
    """Server-derived facts. Never taken from the draft or the request body."""

    owner_athlete_id: str
    current_version: int
    current_duration_s: float | None
    readiness_state: str  # green | caution | stop | unknown
    evidence_exists: Callable[[str], bool]
    template_exists: Callable[[str], bool]
    auto_apply_reductions: bool = False
    now: datetime | None = None


@dataclass(frozen=True, slots=True)
class PolicyResult:
    ok: bool
    codes: tuple[str, ...]
    requires_confirmation: bool
    load_effect: str  # reduce | neutral | increase | unknown
    validator_version: str = VALIDATOR_VERSION


def _change_effect(c: Change, current_duration_s: float | None) -> str | None:
    if c.path == "/durationSeconds" and isinstance(c.value, (int, float)):
        if current_duration_s is None:
            return "unknown"
        if c.value == current_duration_s:
            return "neutral"
        return "reduce" if c.value < current_duration_s else "increase"
    if c.path in ("/strength/volumeScale", "/targets/intensityScale") and isinstance(
        c.value, (int, float)
    ):
        return "reduce" if c.value < 1 else "increase" if c.value > 1 else "neutral"
    if c.path == "/status" and c.value in ("cancelled", "skipped"):
        return "reduce"
    if c.path in ("/templateId", "/workoutVersionId"):
        return "unknown"  # needs template comparison by the caller
    return None


def _load_effect(draft: RecommendationDraft, current_duration_s: float | None) -> str:
    if draft.recommendation_type in (RecType.CANCEL, RecType.SAFETY_STOP):
        return "reduce"
    effects = {e for c in draft.changes if (e := _change_effect(c, current_duration_s))}
    for effect in ("increase", "unknown", "reduce"):
        if effect in effects:
            return effect
    return "neutral"


def _check_change(c: Change, ctx: PolicyContext) -> list[str]:
    codes: list[str] = []
    if c.path not in ALLOWED_PATHS:
        return ["POLICY_PATH_NOT_ALLOWED"]
    if c.op not in ("replace", "add", "remove"):
        return ["POLICY_OP_NOT_ALLOWED"]
    if c.path == "/durationSeconds" and (
        not isinstance(c.value, int) or isinstance(c.value, bool) or not 300 <= c.value <= 8 * 3600
    ):
        codes.append("POLICY_DURATION_INVALID")
    if c.path in ("/strength/volumeScale", "/targets/intensityScale") and (
        not isinstance(c.value, (int, float)) or not 0 < c.value <= 1.2
    ):
        codes.append("POLICY_SCALE_INVALID")
    if c.path == "/templateId" and (
        not isinstance(c.value, str) or not ctx.template_exists(c.value)
    ):
        codes.append("POLICY_TEMPLATE_NOT_IN_REVIEWED_LIBRARY")
    if c.path == "/status" and c.value not in ("scheduled", "cancelled", "skipped"):
        codes.append("POLICY_STATUS_INVALID")
    return codes


def validate_recommendation(draft: RecommendationDraft, ctx: PolicyContext) -> PolicyResult:
    """Deterministic policy (AI_AGENT section 7 order). Rejection is a normal outcome."""
    codes: list[str] = []
    if not draft.reason_codes:
        codes.append("POLICY_REASON_CODES_REQUIRED")
    if draft.athlete_id != ctx.owner_athlete_id:
        codes.append("AUTHZ_SUBJECT_MISMATCH")
    if draft.subject.expected_version != ctx.current_version:
        codes.append("POLICY_STALE_VERSION")
    for ref in draft.evidence_refs:
        if not ctx.evidence_exists(ref):
            codes.append("POLICY_EVIDENCE_NOT_FOUND")
            break
    for c in draft.changes:
        codes.extend(_check_change(c, ctx))
    effect = _load_effect(draft, ctx.current_duration_s)
    if ctx.readiness_state == "stop" and draft.recommendation_type not in (
        RecType.CANCEL,
        RecType.SAFETY_STOP,
        RecType.REQUEST_INFO,
    ):
        codes.append("SAFETY_STOP_ONLY_ALLOWS_CANCEL")
    if ctx.readiness_state in ("caution", "unknown") and effect == "increase":
        codes.append("SAFETY_NO_LOAD_INCREASE_WHEN_NOT_GREEN")
    if ctx.now and draft.expires_at and draft.expires_at <= ctx.now:
        codes.append("POLICY_EXPIRED")
    requires = True
    if effect == "reduce" and ctx.auto_apply_reductions and not codes:
        requires = False
    return PolicyResult(not codes, tuple(dict.fromkeys(codes)), requires, effect)


# ------------------------------------------------------------------ state machine

TRANSITIONS: Mapping[Status, frozenset[Status]] = {
    Status.DRAFT: frozenset({Status.POLICY_REJECTED, Status.PENDING, Status.ACCEPTED}),
    Status.PENDING: frozenset({Status.REJECTED, Status.EXPIRED, Status.ACCEPTED}),
    Status.ACCEPTED: frozenset({Status.APPLIED, Status.FAILED}),
    Status.FAILED: frozenset({Status.APPLIED}),
}


class InvalidTransition(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Decision:
    actor_type: str  # athlete | system | ai | coach
    actor_id: str
    to: Status
    at: datetime
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class Recommendation:
    id: str
    draft: RecommendationDraft
    source: Source
    status: Status = Status.DRAFT
    policy: PolicyResult | None = None
    decisions: tuple[Decision, ...] = field(default_factory=tuple)


def transition(rec: Recommendation, decision: Decision) -> Recommendation:
    allowed = TRANSITIONS.get(rec.status, frozenset())
    if decision.to not in allowed:
        raise InvalidTransition(f"{rec.status} -> {decision.to} not allowed")
    if decision.to == Status.ACCEPTED:
        if decision.actor_type in {rec.source.value, "ai"}:
            raise InvalidTransition("the source of a recommendation cannot accept it")
        if rec.status == Status.DRAFT and (rec.policy is None or rec.policy.requires_confirmation):
            raise InvalidTransition("confirmation required: draft must go to pending first")
        if rec.policy is None or not rec.policy.ok:
            raise InvalidTransition("cannot accept a recommendation that failed policy")
    if decision.to == Status.PENDING and (rec.policy is None or not rec.policy.ok):
        raise InvalidTransition("policy validation must pass before pending")
    if decision.to == Status.POLICY_REJECTED and (rec.policy is None or rec.policy.ok):
        raise InvalidTransition("policy_rejected requires a failed policy result")
    return replace(rec, status=decision.to, decisions=(*rec.decisions, decision))


def submit(rec: Recommendation, ctx: PolicyContext, at: datetime) -> Recommendation:
    """Validate a draft and move it to pending, policy_rejected, or (opt-in) accepted."""
    if rec.status != Status.DRAFT:
        raise InvalidTransition("only drafts can be submitted")
    result = validate_recommendation(rec.draft, ctx)
    rec = replace(rec, policy=result)
    if not result.ok:
        return transition(rec, Decision("system", "policy", Status.POLICY_REJECTED, at))
    if not result.requires_confirmation:
        return transition(
            rec, Decision("athlete_preference", "auto_apply_reductions", Status.ACCEPTED, at)
        )
    return transition(rec, Decision("system", "policy", Status.PENDING, at))


def summarize_codes(recs: Sequence[Recommendation]) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in recs:
        for c in r.draft.reason_codes:
            out[c] = out.get(c, 0) + 1
    return out
