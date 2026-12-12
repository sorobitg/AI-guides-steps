"""Offline tests: governance, tools, and the agent loop against a scripted fake client."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from agency.config import AgencyConfig
from agency.governance import (Decision, EngagementStore, GovernanceGate, QueueApprover, Tier,
                               derive_tier)
from agency.orchestrator import Agency
from agency.tools import ROLE_TOOLSETS, ToolContext, ToolError, compute_finance_metrics, execute

BRIEF = json.loads((Path(__file__).parent.parent / "examples/brief_mx_manufacturer.json").read_text())


# ----------------------------------------------------------------------------- helpers

def text(t): return NS(type="text", text=t)
def tool_use(id_, name, **inp): return NS(type="tool_use", id=id_, name=name, input=inp)
def resp(stop, *content): return NS(stop_reason=stop, content=list(content), stop_details=None,
                                     usage=NS(input_tokens=10, output_tokens=5))


class FakeClient:
    """Returns scripted responses keyed by which system prompt is calling."""

    def __init__(self, scripts: dict[str, list]):
        self.scripts = {k: list(v) for k, v in scripts.items()}
        self.calls = []
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **kw):
        sys_text = kw["system"][0]["text"]
        key = next(k for k in self.scripts if k in sys_text)
        self.calls.append((key, {**kw, "messages": list(kw["messages"])}))
        return self.scripts[key].pop(0)


class AlwaysApprove:
    def decide(self, req): return Decision(True, "tester")


def make_ctx(tmp_path, role="cfo", approver=None):
    store = EngagementStore(tmp_path, "t")
    gate = GovernanceGate(store, approver or QueueApprover())
    return ToolContext(gate, store, role, {t["name"] for t in ROLE_TOOLSETS[role]}), store


# ----------------------------------------------------------------------------- governance

def test_derive_tier_escalates_legal_and_money():
    assert derive_tier(Tier.INTERNAL, "plain notes")[0] == Tier.INTERNAL
    assert derive_tier(Tier.INTERNAL, "⚠️ [LEGAL REVIEW] check LFPDPPP")[0] == Tier.LEGAL
    assert derive_tier(Tier.CLIENT_FACING, "Fee: MXN 85,000 per month")[0] == Tier.MONEY
    assert derive_tier(Tier.CLIENT_FACING, "Fee: R$ 12.000")[0] == Tier.MONEY
    # Internal notes may mention money without escalation.
    assert derive_tier(Tier.INTERNAL, "cash is MXN 2,900,000")[0] == Tier.INTERNAL


def test_model_cannot_deescalate(tmp_path):
    ctx, store = make_ctx(tmp_path)
    out = json.loads(execute("save_deliverable", {
        "title": "Brief", "audience": "client",
        "body_markdown": "Recommend retainer of USD 3,000/month"}, ctx))
    assert out["tier"] == Tier.MONEY and out["status"] == "pending"
    assert not (store.dir / "deliverables/released/brief.md").exists()


def test_pricing_is_gated_and_resolvable(tmp_path):
    ctx, store = make_ctx(tmp_path)
    out = json.loads(execute("propose_pricing", {
        "option_name": "Fractional CFO retainer", "monthly_fee": 60000, "currency": "MXN",
        "term_months": 6, "scope_summary": "13-week cash flow, monthly close"}, ctx))
    assert out["status"] == "pending"
    req = store.resolve(out["approval_id"], True, "partner")
    assert req.status == "approved"


def test_client_deliverable_released_after_approval(tmp_path):
    ctx, store = make_ctx(tmp_path)
    out = json.loads(execute("save_deliverable", {
        "title": "Resumen Ejecutivo", "audience": "client", "body_markdown": "Prioridades..."}, ctx))
    assert out["tier"] == Tier.CLIENT_FACING
    store.resolve(out["approval_id"], True, "partner")
    assert (store.dir / "deliverables/released/resumen-ejecutivo.md").exists()


def test_least_privilege_pricing(tmp_path):
    ctx, _ = make_ctx(tmp_path, role="cmo")
    with pytest.raises(ToolError):
        execute("propose_pricing", {"option_name": "x", "monthly_fee": 1, "currency": "USD",
                                    "term_months": 1, "scope_summary": "x"}, ctx)


def test_legal_finding_queued(tmp_path):
    ctx, store = make_ctx(tmp_path, role="compliance")
    out = json.loads(execute("record_finding", {
        "title": "Driver classification", "area": "compliance", "severity": "high",
        "detail": "Mixed employee/contractor model", "requires_legal_review": True}, ctx))
    assert out["legal_review_status"] == "pending"
    assert store.load_approvals()[0].tier == Tier.LEGAL


# ----------------------------------------------------------------------------- tools

def test_finance_metrics():
    m = compute_finance_metrics(6_200_000, 4_650_000, 1_700_000, 2_900_000, "MXN")
    assert m["gross_margin_pct"] == 25.0
    assert m["monthly_burn"] == 150_000
    assert m["runway_months"] == 19.3
    assert compute_finance_metrics(100, 10, 10, 50, "USD")["runway_months"] == "not burning cash"
    with pytest.raises(ToolError):
        compute_finance_metrics(-1, 0, 0, 0, "USD")


def test_unknown_country_is_tool_error(tmp_path):
    ctx, _ = make_ctx(tmp_path)
    with pytest.raises(ToolError):
        execute("get_country_profile", {"country_code": "XX"}, ctx)


# ----------------------------------------------------------------------------- loop / orchestration

def test_end_to_end_with_fake_client(tmp_path):
    client = FakeClient({
        "Identity: Chief of Staff": [
            resp("tool_use",
                 tool_use("o1", "consult_specialist", role="cfo", task="Cash diagnosis", context="tight cash"),
                 tool_use("o2", "consult_specialist", role="compliance", task="ISO gap", context="anchor customer")),
            resp("tool_use", tool_use("o3", "save_deliverable", title="Executive Brief",
                                      audience="internal", body_markdown="## Situación\n...")),
            resp("end_turn", text("Executive Brief saved.")),
        ],
        "Fractional CFO": [
            resp("tool_use", tool_use("c1", "compute_finance_metrics", monthly_revenue=6200000,
                                      monthly_cogs=4650000, monthly_opex=1700000,
                                      cash_on_hand=2900000, currency="MXN")),
            resp("end_turn", text("Runway 19.3 months.")),
        ],
        "Compliance & Quality": [
            resp("tool_use", tool_use("q1", "record_finding", title="No document control",
                                      area="compliance", severity="high", detail="...",
                                      requires_legal_review=False)),
            resp("end_turn", text("Gap map ready.")),
        ],
    })
    config = AgencyConfig(runs_dir=tmp_path)
    result = Agency(client, config).run(BRIEF)

    assert result.stop == "end_turn"
    assert sorted(c["role"] for c in result.specialist_calls) == ["cfo", "compliance"]
    assert (Path(result.run_dir) / "deliverables/released/executive-brief.md").exists()
    # Both specialist tool_results returned in ONE user message, in order.
    second_orch = [kw for k, kw in client.calls if k == "Identity: Chief of Staff"][1]
    results = second_orch["messages"][-1]["content"]
    assert [r["tool_use_id"] for r in results] == ["o1", "o2"]
    # Request shape: model, effort, fallbacks, cached system prompt.
    kw = client.calls[0][1]
    assert kw["model"] == "claude-opus-5-5"
    assert kw["fallbacks"] == "default" and kw["betas"] == ["server-side-fallback-2026-07-01"]
    assert kw["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert all(t["strict"] for t in kw["tools"])
    assert result.usage["input_tokens"] > 0


def test_refusal_and_max_tokens_do_not_run_tools(tmp_path):
    refusal = resp("refusal")
    refusal.stop_details = NS(category="general_harms")
    truncated = resp("max_tokens", tool_use("x", "save_deliverable", title="t",
                                             audience="internal", body_markdown="partial"))
    for r, expected in ((refusal, "refusal"), (truncated, "max_tokens")):
        client = FakeClient({"Identity: Chief of Staff": [r]})
        out = Agency(client, AgencyConfig(runs_dir=tmp_path)).run(BRIEF)
        assert out.stop == expected
    assert not list(tmp_path.rglob("released/t.md"))


def test_turn_limit(tmp_path):
    loop_forever = [resp("tool_use", tool_use(f"g{i}", "get_country_profile", country_code="MX"))
                    for i in range(3)]
    client = FakeClient({"Identity: Chief of Staff": loop_forever})
    out = Agency(client, AgencyConfig(runs_dir=tmp_path, max_turns=3)).run(BRIEF)
    assert out.stop == "turn_limit"


def test_brief_validation(tmp_path):
    with pytest.raises(ValueError):
        Agency(FakeClient({}), AgencyConfig(runs_dir=tmp_path)).run({"client_id": "x"})
