"""Shared data contracts. Every subsystem speaks these; none of them know about providers."""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


def new_id() -> str:
    return uuid.uuid4().hex[:12]


class Cap(StrEnum):
    """What a model can do. Router filters on these."""
    CHAT = "chat"
    REASONING = "reasoning"
    CODING = "coding"
    VISION = "vision"
    TOOLS = "tools"
    EMBEDDING = "embedding"


class TaskKind(StrEnum):
    CONVERSATION = "conversation"
    REASONING = "reasoning"
    CODING = "coding"
    VISION = "vision"
    TOOL_USE = "tool_use"


# Capabilities a task kind cannot run without.
REQUIRED_CAPS: dict[TaskKind, set[Cap]] = {
    TaskKind.CONVERSATION: {Cap.CHAT},
    TaskKind.REASONING: {Cap.CHAT},
    TaskKind.CODING: {Cap.CHAT},
    TaskKind.VISION: {Cap.CHAT, Cap.VISION},
    TaskKind.TOOL_USE: {Cap.CHAT, Cap.TOOLS},
}


@dataclass
class Attachment:
    kind: str                 # "image" | "file" | "text"
    data: str                 # path, data URI, or inline text
    name: str = ""


@dataclass
class Request:
    text: str
    channel: str = "chat"     # chat | voice | event | schedule | cli
    session_id: str = "default"
    attachments: list[Attachment] = field(default_factory=list)
    id: str = field(default_factory=new_id)
    ts: float = field(default_factory=time.time)


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any]
    id: str = field(default_factory=new_id)


@dataclass
class Message:
    role: str                 # system | user | assistant | tool
    content: str = ""
    images: list[str] = field(default_factory=list)     # data URIs
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    name: str | None = None


@dataclass
class Intent:
    kind: TaskKind
    complexity: float         # 0..1
    needs_planning: bool = False
    needs_tools: bool = False
    mode: str = "casual"      # personality context: casual | focused | technical | formal | urgent
    confidence: float = 1.0
    reason: str = ""


@dataclass
class Context:
    request: Request
    history: list[Message]
    intent: Intent | None = None
    memories: list[Any] = field(default_factory=list)
    environment: dict[str, Any] = field(default_factory=dict)


@dataclass
class Thinking:
    """A reasoning-trace delta from a thinking model. Never shown as answer text."""
    text: str


@dataclass
class ModelResult:
    content: str
    model: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str = "stop"
    reasoning: str = ""
    usage: dict[str, int] = field(default_factory=dict)
    latency_ms: float = 0.0


@dataclass
class Route:
    """The router's decision: ordered candidates plus why."""
    candidates: list[str]     # model keys, best first; the rest are fallbacks
    reason: str
    scores: dict[str, float] = field(default_factory=dict)


@dataclass
class Response:
    request_id: str
    text: str
    model: str = ""
    ok: bool = True
    error: str = ""
    intent: Intent | None = None
    route: Route | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    latency_ms: float = 0.0


@dataclass
class Chunk:
    """Streaming unit from Core.stream: text deltas and progress events, then exactly one final chunk."""
    delta: str = ""
    final: Response | None = None
    event: "Event | None" = None


@dataclass
class Event:
    type: str                 # dotted, e.g. "model.call", "request.done"
    payload: dict[str, Any] = field(default_factory=dict)
    request_id: str = ""
    source: str = "core"
    ts: float = field(default_factory=time.time)
    id: str = field(default_factory=new_id)
