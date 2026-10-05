"""Scheduling tools: reminders and recurring/background tasks.

`schedule_task` is level 3 on purpose: confirming it IS the workflow approval — the listed tools become the job's
standing grant (only tools at level ≤ 4; level-5 tools can never be pre-approved). Jobs run on the non-interactive
`schedule` channel, so anything outside that grant is refused at run time.
"""
from __future__ import annotations

from datetime import datetime

from nach.tools import tool
from nach.verify import Failure, ToolFailure, Verification

WHEN = {"type": "object", "description": "Exactly one of: at (ISO 8601 local time, e.g. 2026-10-06T17:00), in_minutes, "
                                         "or every ('30m', '2h', 'hourly', 'daily 09:00', 'weekdays 09:00', 'monday 09:00')",
        "properties": {"at": {"type": "string"}, "in_minutes": {"type": "number"}, "every": {"type": "string"}}}


def _sched(ctx):
    if not getattr(ctx, "scheduler", None):
        raise ToolFailure(Failure.PRECONDITION, "the scheduler isn't available")
    return ctx.scheduler


def _view(job: dict) -> dict:
    nxt = datetime.fromtimestamp(job["next_run"]).strftime("%a %d %b %H:%M") if job.get("next_run") else None
    out = {"id": job["id"], "name": job["name"], "schedule": job["schedule"], "next_run": nxt, "status": job["status"],
           "approved_tools": job["approved_tools"], "last_status": job["last_status"]}
    if job.get("deduplicated"):
        out["note"] = "this was already scheduled; nothing new was created"
    return out


async def _verify_job(args, result, ctx):
    job = _sched(ctx).get(result["id"])
    ok = bool(job) and job["status"] == "active" and bool(job["next_run"])
    return Verification(ok, f"job {result['id']} active, next run {result['next_run']}" if ok else "job not scheduled",
                        None if ok else Failure.VERIFICATION_FAILED)


def _create(ctx, name, when, action, tools=None):
    try:
        return _sched(ctx).create(name, when, action, approved_tools=tools)
    except ValueError as e:
        raise ToolFailure(Failure.INVALID_ARGS, str(e)) from e


@tool("reminder_set", "Set a reminder: NACH will notify the user at the given time (or repeatedly).",
      {"type": "object", "properties": {"text": {"type": "string"}, "when": WHEN}, "required": ["text", "when"]},
      risk=2, verify=_verify_job, category="schedule")
async def reminder_set(args, ctx):
    job = _create(ctx, args["text"][:80], args["when"], {"type": "notify", "title": args["text"], "body": ""})
    return _view(job)


@tool("schedule_task", "Schedule NACH to do something later or repeatedly in the background (e.g. 'every weekday at 9 "
      "summarise new notes'). `tools` lists what the job may use without asking; the user approves it once now.",
      {"type": "object", "properties": {
          "name": {"type": "string"}, "when": WHEN,
          "request": {"type": "string", "description": "What NACH should do each time, as an instruction"},
          "tools": {"type": "array", "items": {"type": "string"}}},
       "required": ["name", "when", "request"]},
      risk=3, verify=_verify_job, category="schedule")
async def schedule_task(args, ctx):
    registry = ctx.scheduler.runner.tools if getattr(ctx.scheduler, "runner", None) else None
    tools = args.get("tools") or []
    for t in tools:
        spec = registry.get(t) if registry else None
        if spec is None:
            raise ToolFailure(Failure.INVALID_ARGS, f"unknown tool {t!r}")
        if spec.risk >= 5:
            raise ToolFailure(Failure.PERMISSION_DENIED, f"{t} is restricted (level 5) and can't be pre-approved for a job")
    job = _create(ctx, args["name"], args["when"], {"type": "ask", "request": args["request"]}, tools)
    return _view(job)


@tool("schedule_list", "List scheduled reminders and background jobs.", {"type": "object", "properties": {}},
      risk=0, side_effects=False, category="schedule")
async def schedule_list(args, ctx):
    return {"jobs": [_view(j) for j in _sched(ctx).list()]}


@tool("schedule_cancel", "Cancel a scheduled reminder or job by id.",
      {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
      risk=2, category="schedule")
async def schedule_cancel(args, ctx):
    s = _sched(ctx)
    job = s.get(args["id"])
    if not job:
        raise ToolFailure(Failure.NOT_FOUND, f"no job {args['id']}")
    s.set_status(args["id"], "cancelled")
    return {"id": args["id"], "name": job["name"], "status": "cancelled"}
