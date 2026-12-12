"""CLI.

  python -m agency run examples/brief_mx_manufacturer.json [--interactive]
  python -m agency approvals <client_id>
  python -m agency approve <client_id> <approval_id> [--reviewer NAME] [--note TEXT]
  python -m agency decline <client_id> <approval_id> --note TEXT
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import AgencyConfig
from .governance import TIER_LABELS, ConsoleApprover, EngagementStore, Tier


def _cmd_run(args, config: AgencyConfig) -> int:
    import anthropic

    from .orchestrator import Agency

    brief = json.loads(Path(args.brief).read_text("utf-8"))
    approver = ConsoleApprover(args.reviewer) if args.interactive else None
    agency = Agency(anthropic.Anthropic(), config, approver)
    try:
        result = agency.run(brief)
    except anthropic.AuthenticationError:
        print("Authentication failed. Run `ant auth login` or set ANTHROPIC_API_KEY.", file=sys.stderr)
        return 2
    except anthropic.RateLimitError:
        print("Rate limited after retries; try again later.", file=sys.stderr)
        return 3
    except anthropic.APIStatusError as e:
        print(f"API error {e.status_code}: {e.message}", file=sys.stderr)
        return 4
    except anthropic.APIConnectionError:
        print("Network error reaching the Claude API.", file=sys.stderr)
        return 5

    print(result.summary)
    print(f"\nStop: {result.stop} | files: {result.run_dir}")
    print("Specialists consulted:", ", ".join(c["role"] for c in result.specialist_calls) or "none")
    if result.pending_approvals:
        print("\nPending Timón approvals:")
        for a in result.pending_approvals:
            print(f"  {a['id']}  T{a['tier']}  {a['kind']:<11} {a['title']}")
        print(f"Resolve with: python -m agency approve {brief['client_id']} <id>")
    print(f"\nTokens: {json.dumps(result.usage)}")
    return 0


def _cmd_approvals(args, config: AgencyConfig) -> int:
    store = EngagementStore(config.runs_dir, args.client_id)
    items = store.load_approvals()
    if not items:
        print("No approvals recorded.")
    for a in sorted(items, key=lambda a: (a.status != "pending", -a.tier)):
        print(f"{a.id}  {a.status:<8}  T{a.tier} {TIER_LABELS[Tier(a.tier)]:<38} "
              f"{a.kind:<11} {a.title}  ({a.requested_by})")
    return 0


def _cmd_resolve(args, config: AgencyConfig, approved: bool) -> int:
    store = EngagementStore(config.runs_dir, args.client_id)
    req = store.resolve(args.approval_id, approved, args.reviewer, args.note or "")
    print(f"{req.id} -> {req.status} by {req.reviewer}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="agency", description="LatAm Fractional Executive AI Agency")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="Run an engagement from a client brief JSON")
    r.add_argument("brief")
    r.add_argument("--interactive", action="store_true", help="Approve gated items at the terminal")
    r.add_argument("--reviewer", default="managing-partner")

    a = sub.add_parser("approvals", help="List the Timón approval queue for a client")
    a.add_argument("client_id")

    for name in ("approve", "decline"):
        s = sub.add_parser(name)
        s.add_argument("client_id")
        s.add_argument("approval_id")
        s.add_argument("--reviewer", default="managing-partner")
        s.add_argument("--note", required=(name == "decline"))

    args = p.parse_args(argv)
    config = AgencyConfig()
    if args.cmd == "run":
        return _cmd_run(args, config)
    if args.cmd == "approvals":
        return _cmd_approvals(args, config)
    return _cmd_resolve(args, config, approved=(args.cmd == "approve"))


if __name__ == "__main__":
    sys.exit(main())
