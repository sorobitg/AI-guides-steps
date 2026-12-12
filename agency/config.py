"""Runtime configuration. Override with environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class AgencyConfig:
    # Claude Opus 5.5 is the default for both orchestrator and specialists.
    model: str = field(default_factory=lambda: os.getenv("AGENCY_MODEL", "claude-opus-5-5"))
    # Opus 5.5 defaults to effort "medium"; set it explicitly per role.
    orchestrator_effort: str = field(default_factory=lambda: os.getenv("AGENCY_ORCHESTRATOR_EFFORT", "high"))
    specialist_effort: str = field(default_factory=lambda: os.getenv("AGENCY_SPECIALIST_EFFORT", "medium"))
    max_tokens: int = 16000
    # Hard cap on model round-trips per agent, so a confused loop cannot run away.
    max_turns: int = 12
    # Server-side refusal fallback (Claude API / Anthropic-managed Google Cloud only).
    # Set AGENCY_FALLBACKS=off on Bedrock / Vertex / Foundry.
    use_fallbacks: bool = field(default_factory=lambda: os.getenv("AGENCY_FALLBACKS", "on") != "off")
    runs_dir: Path = field(default_factory=lambda: Path(os.getenv("AGENCY_RUNS_DIR", "runs")))
    max_parallel_specialists: int = 4
