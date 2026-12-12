"""The Agency: wires the orchestrator, specialists, tools and governance together."""

from __future__ import annotations

import json
from dataclasses import dataclass

from . import prompts
from .config import AgencyConfig
from .governance import Approver, EngagementStore, GovernanceGate, QueueApprover
from .loop import AgentResult, run_agent
from .tools import ORCHESTRATOR_TOOLS, ROLE_TOOLSETS, ToolContext

REQUIRED_BRIEF_FIELDS = ("client_id", "company", "country", "industry", "language", "situation")


@dataclass
class EngagementResult:
    summary: str
    stop: str
    run_dir: str
    pending_approvals: list[dict]
    specialist_calls: list[dict]
    usage: dict


class Agency:
    def __init__(self, client, config: AgencyConfig | None = None,
                 approver: Approver | None = None) -> None:
        self.client = client
        self.config = config or AgencyConfig()
        self.approver = approver or QueueApprover()

    def run(self, brief: dict) -> EngagementResult:
        missing = [f for f in REQUIRED_BRIEF_FIELDS if not brief.get(f)]
        if missing:
            raise ValueError(f"Brief is missing required fields: {', '.join(missing)}")

        store = EngagementStore(self.config.runs_dir, brief["client_id"])
        gate = GovernanceGate(store, self.approver)
        store.audit("engagement_start", client_id=brief["client_id"], model=self.config.model)
        calls: list[dict] = []
        totals: dict = {}

        def merge(usage: dict) -> None:
            for k, v in usage.items():
                totals[k] = totals.get(k, 0) + v

        def run_specialist(role: str, task: str, context: str) -> str:
            ctx = ToolContext(gate=gate, store=store, agent_name=role,
                              allowed={t["name"] for t in ROLE_TOOLSETS[role]})
            message = (
                f"Client brief (JSON):\n{json.dumps(brief, ensure_ascii=False, indent=2)}\n\n"
                f"Context from the Chief of Staff:\n{context}\n\nYour task:\n{task}"
            )
            result: AgentResult = run_agent(
                self.client, system=prompts.SPECIALISTS[role], user_message=message,
                tools=ROLE_TOOLSETS[role], ctx=ctx, config=self.config,
                effort=self.config.specialist_effort,
            )
            merge(result.usage)
            calls.append({"role": role, "task": task, "stop": result.stop, "turns": result.turns})
            store.audit("specialist_done", role=role, stop=result.stop, turns=result.turns)
            return result.text

        ctx = ToolContext(gate=gate, store=store, agent_name="chief_of_staff",
                          allowed={t["name"] for t in ORCHESTRATOR_TOOLS},
                          run_specialist=run_specialist)
        result = run_agent(
            self.client, system=prompts.ORCHESTRATOR,
            user_message="New client brief. Produce the Executive Brief.\n\n"
                         + json.dumps(brief, ensure_ascii=False, indent=2),
            tools=ORCHESTRATOR_TOOLS, ctx=ctx, config=self.config,
            effort=self.config.orchestrator_effort,
            parallel_tools=self.config.max_parallel_specialists,
        )
        merge(result.usage)
        pending = [
            {"id": a.id, "tier": a.tier, "kind": a.kind, "title": a.title}
            for a in store.load_approvals() if a.status == "pending"
        ]
        store.audit("engagement_end", stop=result.stop, pending=len(pending), usage=totals)
        return EngagementResult(result.text, result.stop, str(store.dir), pending, calls, totals)
