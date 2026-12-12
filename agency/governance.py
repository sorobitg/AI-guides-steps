"""Timón™ governance layer: tiered human control over agent outputs.

Tier 1  Internal       autonomous            SOP drafts, findings registers, internal notes
Tier 2  Client-facing  review before send    reports, decks, emails to the client
Tier 3  Legal          attorney gate         anything tagged ⚠️ [LEGAL REVIEW], contracts, filings
Tier 4  Money          human approval only   pricing, invoices, retainers, payment terms

Design principle: the model *proposes* a tier, but the gate *derives* the final
tier deterministically from content (legal markers, money amounts). The model can
escalate but never de-escalate. Everything is appended to an audit log.
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import IntEnum
from pathlib import Path
from typing import Protocol


class Tier(IntEnum):
    INTERNAL = 1
    CLIENT_FACING = 2
    LEGAL = 3
    MONEY = 4


TIER_LABELS = {
    Tier.INTERNAL: "Internal — autonomous",
    Tier.CLIENT_FACING: "Client-facing — review before send",
    Tier.LEGAL: "Legal — attorney gate",
    Tier.MONEY: "Money — human approval only",
}

LEGAL_MARKER = "[LEGAL REVIEW]"
# Currency code or symbol adjacent to a number, e.g. "USD 4,500", "$4.500", "R$ 12.000", "4500 MXN".
_MONEY_RE = re.compile(
    r"(?:\b(?:USD|MXN|COP|BRL|DOP|PEN|CLP|ARS|EUR)\b|R\$|US\$|\$)\s?\d[\d.,]*"
    r"|\d[\d.,]*\s?(?:USD|MXN|COP|BRL|DOP|PEN|CLP|ARS|EUR)\b"
)


def derive_tier(proposed: Tier, text: str) -> tuple[Tier, list[str]]:
    """Return the effective tier and the reasons for any escalation."""
    tier, reasons = proposed, []
    if LEGAL_MARKER in text and tier < Tier.LEGAL:
        tier = Tier.LEGAL
        reasons.append("contains ⚠️ [LEGAL REVIEW] marker")
    if proposed >= Tier.CLIENT_FACING and _MONEY_RE.search(text) and tier < Tier.MONEY:
        tier = Tier.MONEY
        reasons.append("client-facing content states a monetary amount")
    return tier, reasons


@dataclass
class ApprovalRequest:
    kind: str  # "deliverable" | "pricing" | "legal_item"
    title: str
    tier: int
    payload: dict
    requested_by: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    status: str = "pending"  # pending | approved | declined
    reviewer: str | None = None
    note: str | None = None
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    decided_at: str | None = None


@dataclass
class Decision:
    approved: bool | None  # None = deferred to the async approval queue
    reviewer: str
    note: str = ""


class Approver(Protocol):
    def decide(self, request: ApprovalRequest) -> Decision: ...


class QueueApprover:
    """Default for unattended runs: defer every gated item to the human queue."""

    def decide(self, request: ApprovalRequest) -> Decision:
        return Decision(approved=None, reviewer="queue", note="Awaiting human review")


class ConsoleApprover:
    """Interactive: ask the operator at the terminal."""

    def __init__(self, reviewer: str = "operator") -> None:
        self.reviewer = reviewer
        self._lock = threading.Lock()  # specialists may run in parallel

    def decide(self, request: ApprovalRequest) -> Decision:
        with self._lock:
            print("\n" + "=" * 72)
            print(f"TIMÓN GATE — Tier {request.tier}: {TIER_LABELS[Tier(request.tier)]}")
            print(f"{request.kind.upper()}: {request.title}  (from {request.requested_by})")
            print("-" * 72)
            print(json.dumps(request.payload, ensure_ascii=False, indent=2)[:4000])
            answer = input("Approve? [y]es / [n]o / [d]efer: ").strip().lower()
            if answer.startswith("y"):
                return Decision(True, self.reviewer)
            if answer.startswith("n"):
                return Decision(False, self.reviewer, input("Reason: ").strip())
            return Decision(None, self.reviewer, "Deferred")


class EngagementStore:
    """File-backed record of one client engagement: deliverables, findings, approvals, audit."""

    def __init__(self, root: Path, client_id: str) -> None:
        safe = re.sub(r"[^a-zA-Z0-9_-]", "_", client_id)
        self.dir = Path(root) / safe
        (self.dir / "deliverables").mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    # -- audit -------------------------------------------------------------
    def audit(self, event: str, **data) -> None:
        record = {"ts": datetime.now(timezone.utc).isoformat(), "event": event, **data}
        with self._lock, open(self.dir / "audit.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")

    # -- approvals -----------------------------------------------------------
    @property
    def _approvals_path(self) -> Path:
        return self.dir / "approvals.json"

    def load_approvals(self) -> list[ApprovalRequest]:
        if not self._approvals_path.exists():
            return []
        return [ApprovalRequest(**r) for r in json.loads(self._approvals_path.read_text("utf-8"))]

    def save_approval(self, req: ApprovalRequest) -> None:
        with self._lock:
            items = {a.id: a for a in self.load_approvals()}
            items[req.id] = req
            self._approvals_path.write_text(
                json.dumps([asdict(a) for a in items.values()], ensure_ascii=False, indent=2), "utf-8"
            )

    def resolve(self, approval_id: str, approved: bool, reviewer: str, note: str = "") -> ApprovalRequest:
        matches = [a for a in self.load_approvals() if a.id == approval_id]
        if not matches:
            raise KeyError(f"No approval with id {approval_id}")
        req = matches[0]
        req.status = "approved" if approved else "declined"
        req.reviewer, req.note = reviewer, note
        req.decided_at = datetime.now(timezone.utc).isoformat()
        self.save_approval(req)
        self.audit("approval_resolved", id=req.id, status=req.status, reviewer=reviewer, note=note)
        if approved and req.kind == "deliverable":
            self._write_deliverable(req.payload["filename"], req.payload["body"], released=True)
        return req

    # -- deliverables ----------------------------------------------------------
    def _write_deliverable(self, filename: str, body: str, released: bool) -> Path:
        sub = "released" if released else "drafts"
        path = self.dir / "deliverables" / sub / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, "utf-8")
        return path

    def append_finding(self, finding: dict) -> None:
        with self._lock, open(self.dir / "findings.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(finding, ensure_ascii=False) + "\n")


class GovernanceGate:
    """Single choke point every side-effecting tool goes through."""

    def __init__(self, store: EngagementStore, approver: Approver) -> None:
        self.store = store
        self.approver = approver

    def submit(self, kind: str, title: str, proposed_tier: Tier, payload: dict,
               requested_by: str, scan_text: str = "") -> ApprovalRequest:
        tier, reasons = derive_tier(proposed_tier, scan_text)
        req = ApprovalRequest(kind=kind, title=title, tier=int(tier), payload=payload,
                              requested_by=requested_by)
        if reasons:
            self.store.audit("tier_escalated", id=req.id, from_tier=int(proposed_tier),
                             to_tier=int(tier), reasons=reasons)

        if tier == Tier.INTERNAL:
            req.status, req.reviewer = "approved", "auto:tier1"
            req.decided_at = req.created_at
        else:
            decision = self.approver.decide(req)
            if decision.approved is not None:
                req.status = "approved" if decision.approved else "declined"
                req.reviewer, req.note = decision.reviewer, decision.note
                req.decided_at = datetime.now(timezone.utc).isoformat()
        self.store.save_approval(req)
        self.store.audit("gate_submit", id=req.id, kind=kind, title=title, tier=int(tier),
                         status=req.status, requested_by=requested_by)
        return req
