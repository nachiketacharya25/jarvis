"""Verification and recovery. NACH never assumes success because a tool returned, and never blindly repeats a failure.

- A tool's own `verify` hook checks the world afterwards (file contents, HTTP status, row exists…).
- Failures are classified, and the class decides the recovery:
    transient            → retry once after a short backoff (same args are fine; the world was flaky)
    invalid_args / not_found / precondition / verification_failed / tool_error
                         → hand the evidence back to the model so it can correct course (a *different* attempt)
    permission_denied    → never retried; the model must work without it or explain
    blocked              → an identical call (same tool + same args) already failed: refused and escalated
- Response level: an answer that claims an action that no successful side-effecting tool performed is flagged.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import StrEnum

import httpx


class Failure(StrEnum):
    INVALID_ARGS = "invalid_args"
    PERMISSION_DENIED = "permission_denied"
    NOT_FOUND = "not_found"
    TRANSIENT = "transient"
    PRECONDITION = "precondition"
    TOOL_ERROR = "tool_error"
    VERIFICATION_FAILED = "verification_failed"
    NONZERO_EXIT = "nonzero_exit"
    BLOCKED = "blocked"


@dataclass
class Verification:
    ok: bool
    evidence: str = ""
    failure: Failure | None = None


class ToolFailure(Exception):
    """Raised by tools to report a classified failure."""

    def __init__(self, failure: Failure, msg: str):
        super().__init__(msg)
        self.failure = failure


def classify(exc: BaseException) -> Failure:
    if isinstance(exc, ToolFailure):
        return exc.failure
    if isinstance(exc, FileNotFoundError):
        return Failure.NOT_FOUND
    if isinstance(exc, (FileExistsError, IsADirectoryError, NotADirectoryError, PermissionError)):
        return Failure.PRECONDITION
    if isinstance(exc, (TimeoutError, httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError, ConnectionError)):
        return Failure.TRANSIENT
    if isinstance(exc, (ValueError, KeyError, TypeError)):
        return Failure.INVALID_ARGS
    return Failure.TOOL_ERROR


def signature(name: str, args: dict) -> str:
    return name + ":" + json.dumps(args, sort_keys=True, default=str)


class Recovery:
    """Per-request memory of what failed, so the same mistake isn't made twice."""

    RETRY_ONCE = {Failure.TRANSIENT}

    def __init__(self, max_transient_retries: int = 1):
        self.max_transient_retries = max_transient_retries
        self.failed: dict[str, Failure] = {}

    def blocked(self, name: str, args: dict) -> Failure | None:
        """An identical call already failed for a non-transient reason → don't run it again."""
        return self.failed.get(signature(name, args))

    def record(self, name: str, args: dict, failure: Failure | None, changed_world: bool = False) -> None:
        if failure and failure not in self.RETRY_ONCE:
            self.failed[signature(name, args)] = failure
        elif changed_world:
            # Something was changed since those failures (a file edited, a page clicked): repeating a call that
            # failed before is no longer blind — e.g. re-running tests after fixing the code.
            self.failed.clear()

    def should_retry(self, failure: Failure, attempt: int) -> bool:
        return failure in self.RETRY_ONCE and attempt < self.max_transient_retries

    @staticmethod
    def advice(failure: Failure) -> str:
        return {
            Failure.INVALID_ARGS: "Fix the arguments and try again, or use a different tool.",
            Failure.NOT_FOUND: "The target doesn't exist. Check the name/path, or ask the user.",
            Failure.PRECONDITION: "The current state doesn't allow this. Inspect the state first or choose another approach.",
            Failure.PERMISSION_DENIED: "Not permitted. Do NOT retry this; continue without it or tell the user what's needed.",
            Failure.VERIFICATION_FAILED: "The action ran but the result could not be verified. Inspect before retrying.",
            Failure.TOOL_ERROR: "The tool itself failed. Try a different approach.",
            Failure.TRANSIENT: "A temporary error persisted after a retry. Tell the user.",
            Failure.NONZERO_EXIT: "The command ran but failed. Read its output, fix the cause, and only then run it again.",
            Failure.BLOCKED: "This exact call already failed. Do not repeat it; change approach or explain to the user.",
        }[failure]


# "I've created the file" with no file-creating tool behind it is a fabricated action.
_VERBS = (r"created|saved|wrote|written|sent|emailed|deleted|removed|moved|renamed|scheduled|booked|opened|launched|"
          r"installed|posted|trashed|uploaded|downloaded|updated|edited|added|quit|closed|typed|clicked|pressed|ran|"
          r"executed|captured|started|stopped|killed")
_CLAIM = re.compile(
    rf"\b(I(?:'ve| have| just)?|Done[,.!]? I(?:'ve)?|Successfully)\s+(?:already\s+)?({_VERBS})\b|"
    rf"\b(command|action|task|request|operation)s? (?:was |were |has been |have been )?(executed|completed|performed|run)\b|"
    rf"\b(it|the (app|file|note|message|email|screenshot|window|application|command)|\w+) (?:has|have) been ({_VERBS})\b|"
    rf"\b(screenshot|file|note) (saved|captured|created)\b", re.I)


def unbacked_claim(text: str, successful_actions: int) -> str | None:
    """Return the offending phrase if the text claims an action none of the tools performed."""
    if successful_actions:
        return None
    m = _CLAIM.search(text)
    return m.group(0) if m else None
