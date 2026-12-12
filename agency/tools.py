"""Client-side tools. All are `strict` so inputs are schema-valid; every side
effect is routed through the GovernanceGate.

Arithmetic lives here, not in the model: agents call `compute_finance_metrics`
instead of doing sums in prose, which removes a whole class of hallucination.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Callable

from .countries import COUNTRY_PROFILES, get_profile
from .governance import EngagementStore, GovernanceGate, Tier

SPECIALIST_ROLES = ["cfo", "coo", "cmo", "cto", "compliance", "growth"]
CURRENCIES = ["USD", "MXN", "COP", "BRL", "DOP", "PEN", "CLP", "ARS"]


def _strict(name: str, description: str, properties: dict, required: list[str] | None = None) -> dict:
    return {
        "name": name,
        "description": description,
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": required if required is not None else list(properties),
            "additionalProperties": False,
        },
    }


# --------------------------------------------------------------------------- definitions

GET_COUNTRY_PROFILE = _strict(
    "get_country_profile",
    "Look up orientation notes for a LatAm country: currency, tax authority, e-invoicing "
    "regime, data-protection law. Returns a verification caveat; anything you rely on from "
    "it in client-facing text must be tagged ⚠️ [LEGAL REVIEW].",
    {"country_code": {"type": "string", "enum": sorted(COUNTRY_PROFILES)}},
)

COMPUTE_FINANCE_METRICS = _strict(
    "compute_finance_metrics",
    "Deterministically compute gross margin, operating burn, and cash runway from monthly "
    "figures. Always use this instead of doing arithmetic yourself.",
    {
        "monthly_revenue": {"type": "number"},
        "monthly_cogs": {"type": "number"},
        "monthly_opex": {"type": "number"},
        "cash_on_hand": {"type": "number"},
        "currency": {"type": "string", "enum": CURRENCIES},
    },
)

RECORD_FINDING = _strict(
    "record_finding",
    "Add an item to the engagement's internal findings register (Tier 1). Set "
    "requires_legal_review=true for anything touching law, contracts, labor classification, "
    "tax filings, or data protection — it will be queued for an attorney.",
    {
        "title": {"type": "string"},
        "area": {"type": "string", "enum": ["finance", "operations", "marketing", "technology",
                                             "compliance", "commercial"]},
        "severity": {"type": "string", "enum": ["low", "medium", "high", "critical"]},
        "detail": {"type": "string"},
        "requires_legal_review": {"type": "boolean"},
    },
)

PROPOSE_PRICING = _strict(
    "propose_pricing",
    "Submit a pricing option for human approval (Tier 4 — money). You may NOT present any "
    "fee to the client unless this returns status 'approved'. Pending means: describe the "
    "option as 'pending partner approval' without the figure.",
    {
        "option_name": {"type": "string"},
        "monthly_fee": {"type": "number"},
        "currency": {"type": "string", "enum": CURRENCIES},
        "term_months": {"type": "integer"},
        "scope_summary": {"type": "string"},
    },
)

SAVE_DELIVERABLE = _strict(
    "save_deliverable",
    "Save a deliverable. audience='internal' is saved immediately (Tier 1). "
    "audience='client' goes to human review (Tier 2) and is auto-escalated to Tier 3 if it "
    "contains ⚠️ [LEGAL REVIEW] or Tier 4 if it states monetary amounts.",
    {
        "title": {"type": "string"},
        "audience": {"type": "string", "enum": ["internal", "client"]},
        "body_markdown": {"type": "string"},
    },
)

CONSULT_SPECIALIST = _strict(
    "consult_specialist",
    "Delegate a focused task to one fractional-executive specialist agent and get its "
    "analysis back. Call several in the same turn when their work is independent — they run "
    "in parallel. Roles: cfo (finance, cash, unit economics), coo (process, SOPs, KPIs), "
    "cmo (positioning, demand gen), cto (systems, data, AI automation), compliance "
    "(ISO 9001-based quality, data protection, regulatory gaps), growth (proposals, offer design).",
    {
        "role": {"type": "string", "enum": SPECIALIST_ROLES},
        "task": {"type": "string", "description": "One concrete job with the expected output."},
        "context": {"type": "string", "description": "Relevant facts from the brief or other specialists."},
    },
)

SPECIALIST_TOOLS = [GET_COUNTRY_PROFILE, COMPUTE_FINANCE_METRICS, RECORD_FINDING,
                    PROPOSE_PRICING, SAVE_DELIVERABLE]
ORCHESTRATOR_TOOLS = [CONSULT_SPECIALIST, GET_COUNTRY_PROFILE, SAVE_DELIVERABLE]

# Least privilege: only CFO and Growth may put a price in front of the gate.
ROLE_TOOLSETS: dict[str, list[dict]] = {
    role: [t for t in SPECIALIST_TOOLS
           if t["name"] != "propose_pricing" or role in ("cfo", "growth")]
    for role in SPECIALIST_ROLES
}


# --------------------------------------------------------------------------- execution

class ToolError(Exception):
    """Raised for bad input; returned to the model as an is_error tool_result."""


@dataclass
class ToolContext:
    gate: GovernanceGate
    store: EngagementStore
    agent_name: str
    allowed: set[str]
    run_specialist: Callable[[str, str, str], str] | None = None


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "deliverable"


def compute_finance_metrics(monthly_revenue: float, monthly_cogs: float, monthly_opex: float,
                            cash_on_hand: float, currency: str) -> dict:
    if min(monthly_revenue, monthly_cogs, monthly_opex, cash_on_hand) < 0:
        raise ToolError("Figures must be non-negative.")
    gross_profit = monthly_revenue - monthly_cogs
    gross_margin = (gross_profit / monthly_revenue) if monthly_revenue else None
    net_monthly = gross_profit - monthly_opex
    burn = -net_monthly if net_monthly < 0 else 0.0
    runway = (cash_on_hand / burn) if burn else None
    return {
        "currency": currency,
        "gross_profit": round(gross_profit, 2),
        "gross_margin_pct": round(gross_margin * 100, 1) if gross_margin is not None else None,
        "net_monthly_cash_flow": round(net_monthly, 2),
        "monthly_burn": round(burn, 2),
        "runway_months": round(runway, 1) if runway is not None else "not burning cash",
    }


def execute(name: str, args: dict, ctx: ToolContext) -> str:
    """Run one tool. Returns a JSON string for the tool_result content."""
    if name not in ctx.allowed:
        raise ToolError(f"Tool '{name}' is not available to {ctx.agent_name}.")
    ctx.store.audit("tool_call", agent=ctx.agent_name, tool=name)

    if name == "get_country_profile":
        try:
            return json.dumps(get_profile(args["country_code"]), ensure_ascii=False)
        except KeyError as e:
            raise ToolError(str(e)) from e

    if name == "compute_finance_metrics":
        return json.dumps(compute_finance_metrics(**args))

    if name == "record_finding":
        finding = {**args, "by": ctx.agent_name}
        ctx.store.append_finding(finding)
        result = {"recorded": True}
        if args["requires_legal_review"]:
            req = ctx.gate.submit("legal_item", args["title"], Tier.LEGAL, finding,
                                  ctx.agent_name)
            result.update(legal_review_id=req.id, legal_review_status=req.status)
        return json.dumps(result)

    if name == "propose_pricing":
        if args["monthly_fee"] <= 0 or args["term_months"] <= 0:
            raise ToolError("monthly_fee and term_months must be positive.")
        req = ctx.gate.submit("pricing", args["option_name"], Tier.MONEY, args, ctx.agent_name)
        return json.dumps({"approval_id": req.id, "status": req.status,
                           "instruction": "Only quote this figure if status is 'approved'."})

    if name == "save_deliverable":
        filename = f"{_slug(args['title'])}.md"
        body = f"# {args['title']}\n\n{args['body_markdown']}\n"
        if args["audience"] == "internal":
            path = ctx.store._write_deliverable(filename, body, released=True)
            req = ctx.gate.submit("deliverable", args["title"], Tier.INTERNAL,
                                  {"filename": filename, "audience": "internal"},
                                  ctx.agent_name, scan_text=body)
            return json.dumps({"saved": str(path), "tier": req.tier, "status": req.status})
        draft = ctx.store._write_deliverable(filename, body, released=False)
        req = ctx.gate.submit("deliverable", args["title"], Tier.CLIENT_FACING,
                              {"filename": filename, "audience": "client", "body": body},
                              ctx.agent_name, scan_text=body)
        if req.status == "approved":
            ctx.store._write_deliverable(filename, body, released=True)
        return json.dumps({"draft": str(draft), "approval_id": req.id, "tier": req.tier,
                           "status": req.status})

    if name == "consult_specialist":
        if ctx.run_specialist is None:
            raise ToolError("Specialists cannot delegate further.")
        return ctx.run_specialist(args["role"], args["task"], args["context"])

    raise ToolError(f"Unknown tool '{name}'.")
