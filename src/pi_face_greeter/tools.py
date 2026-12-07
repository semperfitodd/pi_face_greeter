"""Tools Claude can call during a conversation."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pi_face_greeter.store import Store

Handler = Callable[[dict[str, str]], str]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    handler: Handler
    params: dict[str, str] = field(default_factory=dict)
    """String parameters: name -> description. All are required."""
    max_length: int = 300

    def schema(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "eager_input_streaming": True,
            "input_schema": {
                "type": "object",
                "properties": {
                    name: {"type": "string", "description": text, "maxLength": self.max_length}
                    for name, text in self.params.items()
                },
                "required": list(self.params),
                "additionalProperties": False,
            },
        }

    def validate(self, args: object) -> dict[str, str] | None:
        """Eager input streaming skips server validation, so check the parsed input here."""
        if not isinstance(args, dict) or set(args) != set(self.params):
            return None
        if not all(isinstance(v, str) and 0 < len(v) <= self.max_length for v in args.values()):
            return None
        return args


@dataclass
class Toolbox:
    tools: dict[str, Tool] = field(default_factory=dict)
    ended: bool = False

    def add(self, tool: Tool) -> None:
        self.tools[tool.name] = tool

    def schemas(self) -> list[dict[str, Any]]:
        return [tool.schema() for tool in self.tools.values()]

    def run(self, name: str, args: object) -> tuple[str, bool]:
        """Returns (result text, is_error)."""
        tool = self.tools.get(name)
        if tool is None:
            return f"unknown tool {name}", True
        valid = tool.validate(args)
        if valid is None:
            return json.dumps({"INVALID_JSON": json.dumps(args)}), True
        try:
            return tool.handler(valid), False
        except Exception as exc:
            return f"{name} failed: {exc}", True


END_CONVERSATION = "end_conversation"
LEARN_NAME = "learn_name"


def end_conversation_tool(toolbox: Toolbox) -> Tool:
    def end(_: dict[str, str]) -> str:
        toolbox.ended = True
        return "Conversation will end after your goodbye."

    return Tool(
        name=END_CONVERSATION,
        description=(
            "End the conversation. Call this when the person says goodbye, says they're "
            "done, or clearly wants to stop talking. Say a short goodbye in your text too."
        ),
        handler=end,
    )


def remember_fact_tool(store: Store, person_id: int) -> Tool:
    def remember(args: dict[str, str]) -> str:
        added = store.add_fact(person_id, args["fact"])
        return "Saved." if added else "Already known or not saveable."

    return Tool(
        name="remember_fact",
        description=(
            "Save a lasting fact about the person you're talking with, such as family, work, "
            "hobbies, plans, or preferences, so you can bring it up in future conversations. "
            "Don't save small talk, moods, or anything about other people. Don't mention "
            "that you're saving it."
        ),
        handler=remember,
        params={"fact": "One short third-person sentence, e.g. 'Plays hockey on Thursdays.'"},
        max_length=200,
    )


LearnName = Callable[[str], int]
"""Saves a stranger under the name they gave and returns their new (pending) person id."""


def learn_name_tool(toolbox: Toolbox, store: Store, save: LearnName) -> Tool:
    def learn(args: dict[str, str]) -> str:
        person_id = save(args["name"])
        toolbox.tools.pop(LEARN_NAME)
        toolbox.add(remember_fact_tool(store, person_id))
        return "Saved. You'll recognize them next time once the owner approves."

    return Tool(
        name=LEARN_NAME,
        description=(
            "Call this once the person tells you their name, so you can recognize their face "
            "next time. Use the name they want to be called, capitalized normally."
        ),
        handler=learn,
        params={"name": "Their first name, or the name they gave."},
        max_length=60,
    )


def conversation_tools(
    store: Store, person_id: int | None, learn_name: LearnName | None = None
) -> Toolbox:
    toolbox = Toolbox()
    toolbox.add(end_conversation_tool(toolbox))
    if person_id is not None:
        toolbox.add(remember_fact_tool(store, person_id))
    elif learn_name is not None:
        toolbox.add(learn_name_tool(toolbox, store, learn_name))
    return toolbox
