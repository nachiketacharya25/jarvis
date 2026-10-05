"""Execution: calling models (with fallback, deadlines, thinking budgets) and running tool loops.
Shared by Core's direct path, agents and the planner, so there is exactly one way NACH calls a model or a tool.

Streams yield:  str (answer text) | Event (progress: tool calls, results) | ModelResult (final)
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from .bus import Bus
from .models import ModelError, Models
from .obs import redact
from .permissions import Permissions, SecretAccess
from .tools import Tool, ToolContext, Tools, validate
from .types import Event, Message, ModelResult, Route, Thinking, ToolCall
from .verify import Failure, Recovery, Verification, classify

log = logging.getLogger("nach.execute")

_ACTION = re.compile(r"\b(write|create|save|store|add|append|update|edit|move|rename|trash|delete|remove|record|"
                     r"draft|file|note it|put)\b", re.I)


async def call_models(bus: Bus, models: Models, rid: str, route: Route, messages: list[Message],
                      tools: list[dict] | None = None, schema: dict | None = None,
                      max_tokens: int | None = None) -> AsyncIterator[str | ModelResult]:
    """Try candidates in order. Fallback only before any text has streamed — never splice two models' output.
    Each call has a wall-clock deadline and (for thinking models) a reasoning budget."""
    for key in route.candidates:
        spec = models.specs[key]
        await bus.emit("model.call", rid, model=key, id=spec.id, tools=len(tools or []))
        streamed, pending, thought, last_tick = False, "", 0, time.monotonic()
        deadline = time.monotonic() + spec.max_seconds
        agen = models.stream(key, messages, tools, schema, max_tokens).__aiter__()
        try:
            while True:
                # Deadline wraps only the wait for the next chunk — never a yield (asyncio cancel-scope pitfall).
                try:
                    item = await asyncio.wait_for(agen.__anext__(), max(0.01, deadline - time.monotonic()))
                except StopAsyncIteration:
                    break
                except TimeoutError:
                    raise ModelError("timeout", f"no result within {spec.max_seconds:.0f}s", key) from None
                if isinstance(item, Thinking):
                    thought += len(item.text)
                    if spec.think_budget and thought > spec.think_budget:
                        raise ModelError("budget", f"thinking exceeded {spec.think_budget} chars", key)
                    if time.monotonic() - last_tick > 1.5:
                        last_tick = time.monotonic()
                        await bus.emit("model.thinking", rid, model=key, chars=thought)
                    continue
                if isinstance(item, str):
                    if not streamed and not item.strip():
                        pending += item        # hold leading whitespace: an all-blank reply must still fall back
                        continue
                    if not streamed:
                        item, streamed = (pending + item).lstrip(), True
                    yield item
                else:
                    if not item.content.strip() and not item.tool_calls and not streamed:
                        raise ModelError("bad_response", "empty response", key)
                    await bus.emit("model.result", rid, model=key, latency_ms=round(item.latency_ms),
                                   finish=item.finish_reason, usage=item.usage, reasoning_chars=len(item.reasoning),
                                   tool_calls=[t.name for t in item.tool_calls])
                    yield item
            return
        except ModelError as e:
            if e.kind != "budget":         # an over-long think is not a sick model
                models.mark_failed(key)
            await bus.emit("model.failed", rid, model=key, kind=e.kind, error=str(e), streamed=streamed)
            log.warning("model %s failed: %s", key, e)
            if streamed:
                return
        finally:
            await agen.aclose()


# ------------------------------------------------------------------ tool runner
@dataclass
class Outcome:
    call: ToolCall
    ok: bool
    result: Any = None
    failure: Failure | None = None
    error: str = ""
    evidence: str = ""
    level: int = 0
    by: str = ""
    side_effects: bool = False
    attempts: int = 0
    ms: float = 0.0

    def message(self, recovery: Recovery) -> Message:
        """What the model sees: the result, or the failure with what to do about it."""
        if self.ok:
            body = json.dumps(self.result, default=str, ensure_ascii=False)
            if len(body) > 8000:
                body = body[:8000] + "…[truncated]"
            if self.evidence:
                body += f"\n[verified: {self.evidence}]"
        else:
            body = f"ERROR ({self.failure}): {self.error}\nWhat to do: {recovery.advice(self.failure)}"
        return Message("tool", body, name=self.call.name, tool_call_id=self.call.id)

    def payload(self) -> dict:
        return {"tool": self.call.name, "args": redact(self.call.arguments), "ok": self.ok,
                "failure": self.failure.value if self.failure else None, "error": self.error[:300],
                "evidence": self.evidence[:300], "level": self.level, "by": self.by, "attempts": self.attempts,
                "ms": round(self.ms)}


class ToolRunner:
    """validate → scope → authorize (the only path to run) → run with timeout (retry once if transient) → verify."""

    def __init__(self, tools: Tools, permissions: Permissions, bus: Bus, secrets=None):
        self.tools, self.permissions, self.bus, self.secrets = tools, permissions, bus, secrets

    async def execute(self, call: ToolCall, ctx: ToolContext, recovery: Recovery,
                      scope: set[str] | None = None, max_risk: int | None = None) -> Outcome:
        t0 = time.perf_counter()
        out = await self._execute(call, ctx, recovery, scope, max_risk)
        out.ms = (time.perf_counter() - t0) * 1000
        recovery.record(call.name, call.arguments, None if out.ok else out.failure,
                        changed_world=out.ok and out.side_effects and out.level >= 2)
        await self.bus.emit("tool.result", ctx.request_id, source="tools", **out.payload())
        return out

    async def _execute(self, call, ctx, recovery, scope, max_risk) -> Outcome:
        tool: Tool | None = self.tools.get(call.name)
        if tool is None:
            names = ", ".join(sorted(scope or self.tools.tools))
            return Outcome(call, False, failure=Failure.INVALID_ARGS, error=f"unknown tool {call.name!r}; available: {names}")
        if scope is not None and call.name not in scope:
            return Outcome(call, False, failure=Failure.PERMISSION_DENIED, error=f"{call.name} is outside this agent's scope")
        if "_raw" in call.arguments:
            return Outcome(call, False, failure=Failure.INVALID_ARGS, error=f"arguments were not valid JSON: {call.arguments['_raw'][:200]}")
        errs = validate(tool.params, call.arguments)
        if errs:
            return Outcome(call, False, failure=Failure.INVALID_ARGS, error="; ".join(errs))
        if prior := recovery.blocked(call.name, call.arguments):
            return Outcome(call, False, failure=Failure.BLOCKED, error=f"this exact call already failed ({prior})")
        await self.bus.emit("tool.call", ctx.request_id, source="tools", tool=call.name, args=redact(call.arguments))
        try:
            level, why = self.permissions.level_for(tool, call.arguments, ctx)
        except Exception as e:      # risk_for itself can reject arguments (e.g. empty path)
            return Outcome(call, False, failure=classify(e), error=str(e))
        if max_risk is not None and level > max_risk:
            return Outcome(call, False, failure=Failure.PERMISSION_DENIED, level=level,
                           error=f"level {level} exceeds this agent's limit ({max_risk}): {why}")
        decision = await self.permissions.authorize(tool, call.arguments, ctx)
        if not decision.allow:
            return Outcome(call, False, failure=Failure.PERMISSION_DENIED, error=decision.reason,
                           level=decision.level, by=decision.by)

        tctx = ToolContext(**{**ctx.__dict__, "secrets": SecretAccess(self.secrets, tool.secrets, tool.name)})
        attempt = 0
        while True:
            try:
                result = await asyncio.wait_for(tool.run(call.arguments, tctx), tool.timeout)
                break
            except Exception as e:
                failure = Failure.TRANSIENT if isinstance(e, asyncio.TimeoutError) else classify(e)
                if recovery.should_retry(failure, attempt):
                    attempt += 1
                    await self.bus.emit("tool.retry", ctx.request_id, source="tools", tool=call.name,
                                        failure=failure.value, error=str(e)[:200])
                    await asyncio.sleep(0.5 * attempt)
                    continue
                self.permissions.finish(decision.audit_id, f"failed: {failure}: {e}")
                return Outcome(call, False, failure=failure, error=f"{type(e).__name__}: {e}"[:8000],
                               level=decision.level, by=decision.by, side_effects=tool.side_effects, attempts=attempt + 1)

        v = Verification(True, "")
        if tool.verify:
            try:
                v = await tool.verify(call.arguments, result, tctx)
            except Exception as e:
                v = Verification(False, f"verifier crashed: {e}", Failure.VERIFICATION_FAILED)
        self.permissions.finish(decision.audit_id, "ok" if v.ok else f"unverified: {v.evidence}")
        if not v.ok:
            return Outcome(call, False, result=result, failure=v.failure or Failure.VERIFICATION_FAILED,
                           error=v.evidence, level=decision.level, by=decision.by, side_effects=tool.side_effects,
                           attempts=attempt + 1)
        return Outcome(call, True, result=result, evidence=v.evidence, level=decision.level, by=decision.by,
                       side_effects=tool.side_effects, attempts=attempt + 1)


# ------------------------------------------------------------------ tool loop
@dataclass
class LoopState:
    outcomes: list[Outcome] = field(default_factory=list)
    rounds: int = 0
    exhausted: bool = False

    @property
    def successful_actions(self) -> int:
        return sum(1 for o in self.outcomes if o.ok and o.side_effects)


async def tool_loop(bus: Bus, models: Models, runner: ToolRunner, rid: str, route: Route, messages: list[Message],
                    tools: list[Tool], ctx: ToolContext, state: LoopState, *, max_rounds: int = 6,
                    scope: set[str] | None = None, max_risk: int | None = None,
                    recovery: Recovery | None = None, max_tokens: int | None = None,
                    nudge: bool = False) -> AsyncIterator[str | Event | ModelResult]:
    """model → tool calls → results → model …, until the model answers without calling tools.
    nudge: if an action-shaped task ends without a single tool call, remind the model once (small models
    sometimes describe the action instead of doing it)."""
    recovery = recovery or Recovery()
    schemas = [t.schema() for t in tools] or None
    msgs = list(messages)
    task = messages[-1].content if messages else ""
    while True:
        last = state.rounds >= max_rounds
        state.rounds += 1
        if last:
            state.exhausted = True
            msgs.append(Message("system", f"You have used all {max_rounds} tool rounds allowed for this request, so no "
                                          "more tools can run. Answer now with what you have; say plainly that you ran "
                                          "out of steps and what is still incomplete. Don't blame timeouts or errors "
                                          "that didn't happen."))
        result = None
        async for item in call_models(bus, models, rid, route, msgs, None if last else schemas, max_tokens=max_tokens):
            if isinstance(item, str):
                yield item
            else:
                result = item
        if result is None:
            return
        if not result.tool_calls and nudge and schemas and not state.outcomes and not last and _ACTION.search(task):
            nudge = False
            await bus.emit("tool.nudge", rid, source="tools", reason="action task answered without using a tool")
            msgs += [Message("assistant", result.content),
                     Message("user", "You described the result but didn't perform it. This task requires an action: "
                                     "call the appropriate tool now. Don't repeat the text.")]
            continue
        if not result.tool_calls or last:
            yield result
            return
        if result.content.strip():
            yield "\n\n"                      # keep "let me check…" apart from the next round's text
        msgs.append(Message("assistant", result.content, tool_calls=result.tool_calls))
        for call in result.tool_calls:
            out = await runner.execute(call, ctx, recovery, scope=scope, max_risk=max_risk)
            state.outcomes.append(out)
            yield Event(type="tool.result", payload=out.payload(), request_id=rid, source="tools")
            msgs.append(out.message(recovery))
