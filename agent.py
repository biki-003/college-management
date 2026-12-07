"""A small, reusable single-agent runtime on top of the Gemini Interactions API.

One agent = one set of instructions + a registry of tools + a run loop:
the model is called, any tool calls it makes are executed, the results are sent
back, and this repeats until the model answers in plain text.
"""

import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from sqlalchemy.orm import Session

from gemini import chat_model, get_client
from models import User


log = logging.getLogger("agent")


@dataclass
class Source:
    document: str
    location: str


@dataclass
class ToolContext:
    """Everything a tool may need for the current request. Tools report side effects through it."""

    db: Session
    user: User
    turn: str
    data_changed: bool = False
    sources: dict[tuple[str, str], Source] = field(default_factory=dict)

    def mark_changed(self) -> None:
        self.data_changed = True

    def add_source(self, document: str, location: str) -> None:
        self.sources.setdefault((document, location), Source(document, location))


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[..., dict[str, Any]]

    def declaration(self) -> dict[str, Any]:
        return {"type": "function", "name": self.name, "description": self.description, "parameters": self.parameters}


@dataclass
class AgentResult:
    reply: str
    data_changed: bool
    sources: list[Source]


class Agent:
    def __init__(self, name: str, instructions: str, max_rounds: int = 6) -> None:
        self.name = name
        self.instructions = instructions
        self.max_rounds = max_rounds
        self._tools: dict[str, Tool] = {}
        self._memory: dict[int, str] = {}  # user_id -> last Gemini interaction id
        self._reset_hooks: list[Callable[[int], None]] = []

    # ---------- Registration ----------

    def tool(self, name: str, description: str, parameters: dict[str, Any] | None = None):
        """Decorator: register `fn(ctx, **arguments) -> dict` as a tool the model can call."""

        def register(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
            if name in self._tools:
                raise ValueError(f"Tool '{name}' is already registered on agent '{self.name}'.")
            self._tools[name] = Tool(name, description, parameters or {"type": "object", "properties": {}}, fn)
            return fn

        return register

    def on_reset(self, hook: Callable[[int], None]) -> Callable[[int], None]:
        """Decorator: run `hook(user_id)` whenever a user's conversation is reset."""
        self._reset_hooks.append(hook)
        return hook

    @property
    def tools(self) -> list[Tool]:
        return list(self._tools.values())

    # ---------- Memory ----------

    def reset(self, user_id: int) -> None:
        self._memory.pop(user_id, None)
        for hook in self._reset_hooks:
            hook(user_id)

    # ---------- Execution ----------

    def _call_tool(self, ctx: ToolContext, name: str, arguments: dict[str, Any] | None) -> dict[str, Any]:
        tool = self._tools.get(name)
        if tool is None:
            return {"error": f"Unknown tool '{name}'."}
        try:
            return tool.handler(ctx, **(arguments or {}))
        except TypeError:
            return {"error": f"Invalid arguments for '{name}'."}

    def run(self, db: Session, user: User, message: str) -> AgentResult:
        """Run one user turn to completion. Raises on Gemini errors (after resetting the conversation)."""
        ctx = ToolContext(db=db, user=user, turn=uuid.uuid4().hex)
        instructions = self.instructions.format(name=user.full_name)
        declarations = [t.declaration() for t in self.tools]
        previous_id = self._memory.get(user.user_id)
        next_input: Any = message.strip()

        try:
            client, model = get_client(), chat_model()
            for _ in range(self.max_rounds):
                interaction = client.interactions.create(
                    model=model,
                    system_instruction=instructions,
                    input=next_input,
                    tools=declarations,
                    previous_interaction_id=previous_id,
                )
                previous_id = interaction.id
                calls = [s for s in interaction.steps or [] if s.type == "function_call"]
                if not calls:
                    self._memory[user.user_id] = interaction.id
                    return AgentResult(
                        reply=(interaction.output_text or "").strip(),
                        data_changed=ctx.data_changed,
                        sources=list(ctx.sources.values()),
                    )
                next_input = [
                    {
                        "type": "function_result",
                        "name": call.name,
                        "call_id": call.id,
                        "result": [{"type": "text", "text": json.dumps(self._call_tool(ctx, call.name, call.arguments))}],
                    }
                    for call in calls
                ]
        except Exception:
            # A stale or failed conversation shouldn't block the user; start fresh next time.
            self.reset(user.user_id)
            log.exception("Agent '%s' failed", self.name)
            raise

        # Ran out of rounds: the conversation now ends on unanswered tool calls, so drop it.
        self.reset(user.user_id)
        return AgentResult(
            reply="That took too many steps. Could you break the request into smaller parts?",
            data_changed=ctx.data_changed,
            sources=list(ctx.sources.values()),
        )
