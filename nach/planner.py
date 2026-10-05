"""Planning engine: goal → decomposition → dependencies → execution → verification → recovery → completion.

Simple requests never come here (Core executes them directly). A plan is generated as JSON, validated (a DAG of
known agents), shown for approval once if it can do anything consequential, then executed step by step in
dependency order. Every step's result is checked against its success criterion; a failed step triggers a
re-plan of the remaining work (never a blind repeat), up to `max_replans`. State is persisted in `plans`.
"""
from __future__ import annotations

import json
import logging
import re
import time
from difflib import SequenceMatcher
from dataclasses import asdict, dataclass, field
from typing import AsyncIterator

from .agents import AgentResult, Agents
from .bus import Bus
from .execute import call_models
from .models import ModelError, Models
from .permissions import Permissions
from .tools import ToolContext
from .types import Event, Message, ModelResult, Route, new_id
from .verify import Recovery

log = logging.getLogger("nach.planner")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS plans (
    id TEXT PRIMARY KEY, request_id TEXT, goal TEXT, status TEXT, steps TEXT, replans INTEGER,
    created REAL, updated REAL
);
CREATE INDEX IF NOT EXISTS plans_req ON plans(request_id);
"""

PLAN_PROMPT = """You are the planning engine of NACH, a personal AI system. Break the user's request into the fewest
concrete steps that get it done. Each step is executed by one agent with its own tools; later steps receive the
outputs of the steps they depend on.

Available agents:
{agents}

Rules:
- 2 to {max_steps} steps, in execution order. Each step must be independently checkable.
- Use as FEW steps as possible. Don't add steps that only re-check or re-read results: every action is verified
  automatically.
- Never add a step that just tells, answers or reports to the user: NACH writes the final answer from the step
  results automatically. Every step must DO something (find, read, write, analyse).
- Plan ONLY what the user asked for. Never add deliverables they didn't request (notes, files, summaries, messages).
- Don't plan research for things any assistant already knows (capitals, arithmetic, definitions); that is answered
  in the final reply, not in a step.
- depends_on lists the numbers (1-based) of EARLIER steps whose output the step needs ([] if none).
- success: one sentence describing the OUTCOME that proves the step worked (e.g. "a note summarising X exists in the
  vault"). Never invent requirements the user didn't ask for (exact file names, formats, lengths).
- Only use the agents listed. Do not plan steps nobody can do; if part of the request is impossible, plan the rest.
{extra}"""

CHECK_PROMPT = """Decide whether a step of a plan succeeded against its success criterion.
- Tool results are ground truth; the agent's report is only a claim. A claim of an action (file written, note saved)
  needs a matching successful tool result.
- Findings in the report count if the tool results plausibly support them.
- Individual failed tool calls don't matter if the criterion is still met by the successful ones.
- Judge substance, not wording: ignore naming/format details the user never asked for.
Return JSON {"ok": true|false, "reason": "one sentence"}."""


@dataclass
class Step:
    id: str
    description: str
    agent: str
    depends_on: list[str] = field(default_factory=list)
    success: str = ""
    status: str = "pending"          # pending | running | done | failed | skipped
    output: str = ""
    error: str = ""
    attempts: int = 0


@dataclass
class Plan:
    goal: str
    steps: list[Step]
    request_id: str = ""
    id: str = field(default_factory=new_id)
    status: str = "created"          # created | approved | rejected | running | done | partial | failed
    replans: int = 0


_ANSWER_STEP = re.compile(r"^\s*(tell|inform|report( back)?|answer|respond|reply|present|share|state|give)\b.*\b(user|me|them)\b",
                          re.I)


class PlanningFailed(Exception):
    """No valid plan could be made. Core falls back to direct execution."""


class Planner:
    def __init__(self, cfg: dict, models: Models, agents: Agents, permissions: Permissions, bus: Bus, db):
        self.cfg = {"models": ["general", "fast"], "max_steps": 8, "max_replans": 2, "check_model": "fast",
                    "step_complexity": 0.3, "max_seconds": 300, **cfg.get("planner", {})}
        self.models, self.agents, self.permissions, self.bus, self.db = models, agents, permissions, bus, db
        db.executescript(SCHEMA_SQL)

    # ------------------------------------------------------------------ plan generation
    def _route(self, keys: list[str]) -> Route:
        cands = [k for k in keys if k in self.models.specs and self.models.is_available(k)]
        if not cands:
            raise ModelError("unavailable", f"no planner model available among {keys}")
        return Route(candidates=cands, reason="planner")

    def _schema(self) -> dict:
        return {"type": "object", "required": ["goal", "steps"], "properties": {
            "goal": {"type": "string"},
            "steps": {"type": "array", "items": {"type": "object",
                                                 "required": ["description", "agent", "depends_on", "success"],
                                                 "properties": {
                                                     "description": {"type": "string"},
                                                     "agent": {"type": "string", "enum": sorted(self.agents.available(plannable=True))},
                                                     "depends_on": {"type": "array", "items": {"type": "integer"}},
                                                     "success": {"type": "string"}}}}}}

    async def make(self, task: str, rid: str, context: str = "", done: list[Step] | None = None,
                   failure: str = "", prefix: str = "") -> Plan:
        avail = self.agents.available(plannable=True)
        agents = "\n".join(f"- {n}: {s.description} (tools: {', '.join(t.name for t in self.agents.scope(n)) or 'none'})"
                           for n, s in sorted(avail.items()))
        extra = ""
        if done:
            extra += "\nAlready completed — these are DONE; never include them again (their outputs are available):\n" + "\n".join(
                f"- {s.description} → {s.output[:400]}" for s in done)
        if failure:
            extra += (f"\nThe previous attempt failed: {failure}\nPlan ONLY the remaining work, differently, so it avoids "
                      "that failure.")
        system = PLAN_PROMPT.format(agents=agents, max_steps=self.cfg["max_steps"], extra=extra)
        user = (f"Context:\n{context}\n\n" if context else "") + f"Request: {task}"
        msgs = [Message("system", system), Message("user", user)]
        route = self._route(self.cfg["models"])
        errors = ""
        for _ in range(2):                                   # one repair attempt with the validation errors
            if errors:
                msgs = msgs + [Message("user", f"That plan was invalid: {errors}. Return a corrected plan.")]
            result = None
            async for item in call_models(self.bus, self.models, rid, route, msgs, schema=self._schema()):
                if isinstance(item, ModelResult):
                    result = item
            if result is None:
                raise ModelError("unavailable", "no model produced a plan")
            try:
                d = json.loads(result.content)
                # NACH assigns ids by position (models are unreliable at inventing unique ids). Dependencies are
                # earlier step numbers, so a cycle can't even be expressed; a forward reference is rejected below.
                plan = Plan(goal=d["goal"], request_id=rid, steps=[
                    Step(id=f"{prefix}{i}", description=s["description"], agent=s["agent"],
                         depends_on=[f"{prefix}{int(x)}" for x in s.get("depends_on", []) if 0 < int(x) < i],
                         success=s.get("success", ""))
                    for i, s in enumerate(d["steps"], 1)])
            except (json.JSONDecodeError, KeyError, TypeError, ValueError) as e:
                errors = f"malformed JSON ({e})"
                continue
            plan.steps = self._prune(plan.steps, done or [])
            problems = self.validate(plan, known={s.id for s in done or []})
            if not problems:
                return plan
            errors = "; ".join(problems)
        raise ValueError(f"planner could not produce a valid plan: {errors}")

    async def repair(self, task: str, rid: str, context: str, failed: Step, why: str, done: list[Step],
                     prefix: str) -> list[Step]:
        """1-2 replacement steps for a failed step, chained, inheriting its dependencies."""
        failure = (f"Step \"{failed.description}\" (agent: {failed.agent}) failed: {why}\n"
                   "Return ONLY 1 or 2 steps that achieve that same outcome a different way (another agent, tool or "
                   "approach). Do not plan anything else.")
        plan = await self.make(task, rid, context, done=done, failure=failure, prefix=prefix)
        steps = plan.steps[:2]
        for n, s in enumerate(steps):
            s.depends_on = list(failed.depends_on) if n == 0 else [steps[n - 1].id]
        return steps

    @staticmethod
    def _prune(steps: list[Step], done: list[Step]) -> list[Step]:
        """Deterministic clean-up of what small planners do despite instructions:
        - "tell the user …" steps (the synthesis does that) are dropped;
        - re-plans of already-finished work are dropped, and anything depending on them is re-pointed at the
          finished step instead (so the dependency graph stays valid)."""
        remap, kept = {}, []
        for s in steps:
            if _ANSWER_STEP.match(s.description):
                remap[s.id] = None
                continue
            twin = next((d for d in done if SequenceMatcher(None, s.description.lower(),
                                                            d.description.lower()).ratio() > 0.8), None)
            if twin:
                remap[s.id] = twin.id
                continue
            kept.append(s)
        for s in kept:
            s.depends_on = list(dict.fromkeys(x for d in s.depends_on if (x := remap.get(d, d))))
        return kept

    def validate(self, plan: Plan, known: set[str] | None = None) -> list[str]:
        problems, ids, known = [], [s.id for s in plan.steps], known or set()
        if not plan.steps:
            problems.append("plan has no steps")
        if len(plan.steps) > self.cfg["max_steps"]:
            problems.append(f"too many steps ({len(plan.steps)} > {self.cfg['max_steps']})")
        if len(set(ids)) != len(ids):
            problems.append("duplicate step ids")
        avail = self.agents.available(plannable=True)
        for s in plan.steps:
            if s.agent not in avail:
                problems.append(f"step {s.id}: unknown or unavailable agent {s.agent!r}")
            for dep in s.depends_on:
                if dep not in ids and dep not in known:
                    problems.append(f"step {s.id}: depends on unknown step {dep!r}")
        if not problems and self.order(plan) is None:
            problems.append("dependencies contain a cycle")
        return problems

    @staticmethod
    def order(plan: Plan) -> list[Step] | None:
        """Topological order (Kahn), stable by position. None if there's a cycle."""
        local = {s.id for s in plan.steps}
        indeg = {s.id: sum(1 for d in s.depends_on if d in local) for s in plan.steps}
        out, ready = [], [s for s in plan.steps if indeg[s.id] == 0]
        while ready:
            s = ready.pop(0)
            out.append(s)
            for t in plan.steps:
                if s.id in t.depends_on:
                    indeg[t.id] -= 1
                    if indeg[t.id] == 0:
                        ready.append(t)
        return out if len(out) == len(plan.steps) else None

    def risk(self, plan: Plan) -> tuple[int, set[str]]:
        """Highest level the plan could reach and the tools it may use. Tools with dynamic risk (paths,
        overwrites) are assumed able to reach confirmation."""
        level, tools = 0, set()
        for s in plan.steps:
            spec = self.agents.specs[s.agent]
            for t in self.agents.scope(s.agent):
                tools.add(t.name)
                lvl = max(t.risk, 3 if t.risk_for and t.side_effects else 0)
                level = max(level, min(lvl, spec.max_risk))
        return level, tools

    # ------------------------------------------------------------------ execution
    async def run(self, task: str, ctx: ToolContext, system: str, context: str = "",
                  complexity: float = 0.7) -> AsyncIterator[str | Event | ModelResult]:
        rid = ctx.request_id
        try:
            plan = await self.make(task, rid, context)
        except (ModelError, ValueError) as e:
            await self._event("plan.failed", rid, error=str(e))
            raise PlanningFailed(str(e)) from e
        self._save(plan)
        yield await self._event("plan.created", rid, plan_id=plan.id, goal=plan.goal,
                                steps=[{"id": s.id, "agent": s.agent, "description": s.description,
                                        "depends_on": s.depends_on} for s in plan.steps])

        level, tools = self.risk(plan)
        if level >= 3:
            approved = await self.permissions.approve_plan(ctx, plan.goal, [f"[{s.agent}] {s.description}" for s in plan.steps],
                                                           {t for t in tools if self.agents.tools.get(t).risk <= 4}, level)
            plan.status = "approved" if approved else "rejected"
            self._save(plan)
            if not approved:
                yield await self._event("plan.rejected", rid, plan_id=plan.id)
                yield ModelResult(content="Plan not approved, so I didn't run any of it. Tell me what to change.", model="")
                return
            yield await self._event("plan.approved", rid, plan_id=plan.id)

        plan.status = "running"
        recovery = Recovery()
        deadline = time.monotonic() + self.cfg["max_seconds"]
        done: list[Step] = []
        queue = self.order(plan)
        gave_up = False
        while queue:
            if time.monotonic() > deadline:
                yield await self._event("plan.timeout", rid, plan_id=plan.id, seconds=self.cfg["max_seconds"])
                gave_up = True
                break
            step = queue.pop(0)
            deps = [s for s in done if s.id in step.depends_on]
            dep_text = "\n\n".join(f"[{s.id}] {s.description}\n{s.output[:3000]}" for s in deps)
            step.status, step.attempts = "running", step.attempts + 1
            self._save(plan)
            yield await self._event("plan.step.started", rid, plan_id=plan.id, step=step.id, agent=step.agent,
                                    description=step.description)
            res: AgentResult | None = None
            # A single step is a scoped subtask: simpler than the request as a whole, so it can run on a faster model.
            async for item in self.agents.run(step.agent, step.description, ctx,
                                              complexity=min(complexity, self.cfg["step_complexity"]),
                                              context="\n\n".join(x for x in (context, dep_text) if x),
                                              recovery=recovery):
                if isinstance(item, AgentResult):
                    res = item
                elif isinstance(item, Event):
                    yield item                 # agent + tool progress; agent prose isn't shown to the user
            ok, why = await self._check(step, res, rid)
            step.output = res.output if res else ""
            if ok:
                step.status = "done"
                done.append(step)
                self._save(plan)
                yield await self._event("plan.step.done", rid, plan_id=plan.id, step=step.id, reason=why)
                continue
            step.status, step.error = "failed", why
            self._save(plan)
            yield await self._event("plan.step.failed", rid, plan_id=plan.id, step=step.id, reason=why)
            if plan.replans >= self.cfg["max_replans"]:
                gave_up = True
                break
            # Recovery: repair locally. Replace the failed step with 1-2 steps that reach the same outcome another
            # way; finished work and the rest of the plan stay as they are (never a blind repeat, never a redo).
            try:
                repl = await self.repair(task, rid, context, step, why, done, prefix=f"r{plan.replans + 1}_")
            except (ModelError, ValueError) as e:
                yield await self._event("plan.failed", rid, plan_id=plan.id, error=f"repair failed: {e}")
                gave_up = True
                break
            plan.replans += 1
            for s in queue:
                s.depends_on = [repl[-1].id if d == step.id else d for d in s.depends_on]
            i = plan.steps.index(step)
            plan.steps = plan.steps[:i + 1] + repl + plan.steps[i + 1:]   # failed step stays on record
            queue = repl + queue
            self._save(plan)
            yield await self._event("plan.replanned", rid, plan_id=plan.id, replans=plan.replans, replaced=step.id,
                                    steps=[{"id": s.id, "agent": s.agent, "description": s.description} for s in repl])
        for s in queue:
            s.status = "skipped"
        plan.status = "done" if not gave_up else ("partial" if done else "failed")
        self._save(plan)
        yield await self._event("plan.done", rid, plan_id=plan.id, status=plan.status,
                                done=[s.id for s in done], failed=[s.id for s in plan.steps if s.status == "failed"],
                                skipped=[s.id for s in plan.steps if s.status == "skipped"])

        # Synthesis: the user hears from NACH, not from the agents.
        report = "\n\n".join(f"[{s.status.upper()}] {s.description}" + (f"\nResult: {s.output[:2500]}" if s.output else "")
                             + (f"\nProblem: {s.error}" if s.error else "") for s in plan.steps)
        msgs = [Message("system", system),
                Message("user", f"My request: {task}\n\nYou ran a {len(plan.steps)}-step plan (status: {plan.status}). "
                                f"Step results:\n\n{report}\n\nNow answer me directly. Report concrete results "
                                "(paths, notes, findings). If anything failed or was skipped, say so plainly.")]
        try:
            route = self._route(self.cfg["models"])
        except ModelError as e:
            yield ModelResult(content=f"The plan finished ({plan.status}) but no model is available to summarise: {e}", model="")
            return
        async for item in call_models(self.bus, self.models, rid, route, msgs):
            yield item

    async def _check(self, step: Step, res: AgentResult | None, rid: str) -> tuple[bool, str]:
        """Verify a step against its success criterion using tool evidence, not the agent's say-so."""
        if res is None or not res.ok:
            return False, (res.error if res else "agent produced no result") + (
                f" ({'; '.join(res.failures[:3])})" if res and res.failures else "")
        if not self.agents.scope(step.agent):        # a thinking-only agent has no tool evidence to judge by
            return bool(res.output.strip()), "analysis step (no tools); output present"
        key = self.cfg["check_model"]
        if not step.success or key not in self.models.specs or not self.models.is_available(key):
            return True, "agent reported success (no criterion check available)"
        evidence = "\n".join(res.evidence) or "(no tools were used)"
        msgs = [Message("system", CHECK_PROMPT),
                Message("user", f"Step: {step.description}\nSuccess criterion: {step.success}\n"
                                f"Tool evidence:\n{evidence}\nFailures:\n{chr(10).join(res.failures) or '(none)'}\n"
                                f"Agent's report:\n{res.output[:2000]}")]
        try:
            r = await self.models.complete(key, msgs, schema={"type": "object", "required": ["ok", "reason"],
                                                              "properties": {"ok": {"type": "boolean"},
                                                                             "reason": {"type": "string"}}})
            d = json.loads(r.content)
            return bool(d["ok"]), str(d.get("reason", ""))[:300]
        except (ModelError, json.JSONDecodeError, KeyError, TypeError) as e:
            log.warning("step check failed, trusting agent result: %s", e)
            return True, f"criterion check unavailable ({type(e).__name__}); agent reported success"

    async def _event(self, type: str, rid: str, **payload) -> Event:
        return await self.bus.publish(Event(type=type, payload=payload, request_id=rid, source="planner"))

    def _save(self, plan: Plan) -> None:
        now = time.time()
        self.db.execute("INSERT INTO plans VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET status=excluded.status,"
                        " steps=excluded.steps, replans=excluded.replans, updated=excluded.updated",
                        (plan.id, plan.request_id, plan.goal, plan.status, json.dumps([asdict(s) for s in plan.steps]),
                         plan.replans, now, now))

    def get(self, plan_id: str) -> dict | None:
        r = self.db.execute("SELECT * FROM plans WHERE id=?", (plan_id,)).fetchone()
        return {**dict(r), "steps": json.loads(r["steps"])} if r else None

    def recent(self, limit: int = 20) -> list[dict]:
        return [{**dict(r), "steps": json.loads(r["steps"])}
                for r in self.db.execute("SELECT * FROM plans ORDER BY created DESC LIMIT ?", (limit,))]
