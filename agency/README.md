# LatAm Fractional Executive AI Agency — agent system

A multi-agent system that runs a fractional C-suite diagnostic for a LatAm SME
and produces an Executive Brief that a human managing partner can approve.
The playbook it implements is at [`../fractional/index.html`](../fractional/index.html).

## Architecture

```
client brief (JSON)
      │
      ▼
Chief of Staff (orchestrator, effort=high)
      │  consult_specialist  ── run in parallel, results returned in one message
      ├──► CFO ─────────── compute_finance_metrics · record_finding · propose_pricing
      ├──► COO ─────────── record_finding · save_deliverable
      ├──► CMO ─────────── record_finding · save_deliverable
      ├──► CTO / AI ────── record_finding · save_deliverable
      ├──► Compliance ──── get_country_profile · record_finding
      └──► Growth ──────── propose_pricing · save_deliverable
      │
      ▼
Timón gate ── T1 auto · T2 review · T3 attorney · T4 money ──► approvals.json + audit.jsonl
```

| File | Role |
|---|---|
| `prompts.py` | Identity Blocks: one job, scope, output format, guardrails, plus a shared LatAm block (language, currency, honesty rules) |
| `tools.py` | Strict tool schemas and their execution; per-role allow-lists (only CFO and Growth can propose prices) |
| `governance.py` | Tier derivation, approval gate, approvers (queue / console), file-backed engagement store and audit log |
| `loop.py` | Manual agentic loop: refusal, `max_tokens`, `pause_turn` and turn-limit handling; parallel tool execution |
| `orchestrator.py` | Wires orchestrator, specialists and governance for one engagement |
| `countries.py` | Orientation notes for DO, CO, MX, BR, PE, CL, AR (tax authority, e-invoicing, data-protection law), each marked *verify locally* |

### Design decisions

- **Manual loop, not the SDK tool runner.** The gate needs human-in-the-loop
  control, audit logging and conditional execution around every tool call.
- **The gate derives the tier; the model only proposes one.** Client-facing text
  containing `⚠️ [LEGAL REVIEW]` becomes Tier 3, and any monetary amount becomes
  Tier 4. A model can escalate but never de-escalate.
- **No arithmetic in prose.** Finance numbers come from `compute_finance_metrics`.
- **Least privilege.** Specialists cannot delegate, and only CFO and Growth can
  submit a price.
- **Cost and reliability.** Static system prompts with `cache_control`, a fixed
  tool order, explicit `effort` per role, a turn cap, and server-side refusal
  fallback (`fallbacks: "default"`).

## Run it

```bash
pip install -r requirements.txt
ant auth login              # or export ANTHROPIC_API_KEY=...

python -m agency run examples/brief_mx_manufacturer.json            # queue gated items
python -m agency run examples/brief_co_services.json --interactive  # approve at the terminal
python -m agency approvals mx-empaques-demo
python -m agency approve  mx-empaques-demo <approval_id> --reviewer "Partner Name"
python -m agency decline  mx-empaques-demo <approval_id> --note "Fee too low for scope"
```

Outputs go to `runs/<client_id>/`:

- `deliverables/released/`: Tier 1 items and approved items
- `deliverables/drafts/`: client-facing items awaiting review
- `findings.jsonl`: the internal findings register
- `approvals.json`: the Timón queue
- `audit.jsonl`: every tool call, escalation, refusal and decision

The example briefs are fictional companies.

## Configuration (environment variables)

| Variable | Default | Notes |
|---|---|---|
| `AGENCY_MODEL` | `claude-opus-5-5` | |
| `AGENCY_ORCHESTRATOR_EFFORT` | `high` | `low`–`max` |
| `AGENCY_SPECIALIST_EFFORT` | `medium` | Raise for complex engagements, after measuring the difference |
| `AGENCY_FALLBACKS` | `on` | Set `off` on Bedrock / Vertex / Foundry, where server-side fallback is unavailable |
| `AGENCY_RUNS_DIR` | `runs` | |

## Tests

```bash
python -m pytest -q tests     # offline; uses a scripted fake client, no API calls
```

## Before using this with real clients

- Have counsel review the country notes in `countries.py`. They are orientation
  only, last reviewed 2026-12.
- Client personal data sent to the model provider is a cross-border transfer
  under several LatAm data-protection laws. Get client consent and use a data
  processing agreement. ⚠️ [LEGAL REVIEW]
- Swap `EngagementStore` for your CRM or document system when you move past the pilot.
