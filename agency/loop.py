"""Manual agentic loop on the Messages API.

A manual loop (rather than the SDK tool runner) is used on purpose: the Timón
gate needs human-in-the-loop control, audit logging and conditional execution
around every tool call.
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from .config import AgencyConfig
from .tools import ToolContext, ToolError, execute

FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclass
class AgentResult:
    text: str
    stop: str  # end_turn | refusal | max_tokens | turn_limit
    turns: int
    usage: dict = field(default_factory=dict)


def _text_of(content) -> str:
    return "\n".join(b.text for b in content if getattr(b, "type", None) == "text").strip()


def _add_usage(total: dict, usage) -> None:
    for key in ("input_tokens", "output_tokens", "cache_read_input_tokens",
                "cache_creation_input_tokens"):
        total[key] = total.get(key, 0) + (getattr(usage, key, None) or 0)


def run_agent(client, *, system: str, user_message: str, tools: list[dict], ctx: ToolContext,
              config: AgencyConfig, effort: str, parallel_tools: int = 1) -> AgentResult:
    messages: list[dict] = [{"role": "user", "content": user_message}]
    usage: dict = {}
    request = dict(
        model=config.model,
        max_tokens=config.max_tokens,
        # Static system prompt + fixed tool order => stable, cacheable prefix.
        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        tools=tools,
        output_config={"effort": effort},
    )
    if config.use_fallbacks:
        request.update(betas=[FALLBACK_BETA], fallbacks="default")

    for turn in range(1, config.max_turns + 1):
        response = client.beta.messages.create(messages=messages, **request)
        _add_usage(usage, response.usage)
        stop = response.stop_reason

        # Check refusal before reading content.
        if stop == "refusal":
            category = getattr(getattr(response, "stop_details", None), "category", None)
            ctx.store.audit("refusal", agent=ctx.agent_name, category=category)
            return AgentResult(f"[{ctx.agent_name} declined this request (category: {category}).]",
                               "refusal", turn, usage)

        # Append the full content (thinking, fallback and tool_use blocks included).
        messages.append({"role": "assistant", "content": response.content})

        if stop == "pause_turn":
            continue

        if stop == "max_tokens":
            # A tool_use block may be truncated, so do not execute anything.
            ctx.store.audit("max_tokens", agent=ctx.agent_name, turn=turn)
            return AgentResult(_text_of(response.content) + "\n[truncated: max_tokens]",
                               "max_tokens", turn, usage)

        tool_uses = [b for b in response.content if getattr(b, "type", None) == "tool_use"]
        if stop != "tool_use" or not tool_uses:
            return AgentResult(_text_of(response.content), stop or "end_turn", turn, usage)

        def run_one(block) -> dict:
            try:
                args = block.input if isinstance(block.input, dict) else json.loads(block.input)
                content, is_error = execute(block.name, args, ctx), False
            except (ToolError, KeyError, TypeError, ValueError) as e:
                content, is_error = f"Error: {e}", True
                ctx.store.audit("tool_error", agent=ctx.agent_name, tool=block.name, error=str(e))
            result = {"type": "tool_result", "tool_use_id": block.id, "content": content}
            if is_error:
                result["is_error"] = True
            return result

        # Independent calls (e.g. several consult_specialist) run concurrently; all results
        # go back in ONE user message, in the original order.
        if parallel_tools > 1 and len(tool_uses) > 1:
            with ThreadPoolExecutor(max_workers=parallel_tools) as pool:
                results = list(pool.map(run_one, tool_uses))
        else:
            results = [run_one(b) for b in tool_uses]
        messages.append({"role": "user", "content": results})

    ctx.store.audit("turn_limit", agent=ctx.agent_name, max_turns=config.max_turns)
    return AgentResult(f"[{ctx.agent_name} stopped at the {config.max_turns}-turn limit.]",
                       "turn_limit", config.max_turns, usage)
