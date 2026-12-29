"""Tools Claude can call during a conversation."""

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pi_face_greeter.gcal import DAYS, Calendar
from pi_face_greeter.store import Person, Store
from pi_face_greeter.weather import WHEN, Weather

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
    people: dict[str, Person] = field(default_factory=dict)
    """Recognized people in the conversation, by casefolded name."""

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


def remember_fact_tool(store: Store, people: dict[str, Person]) -> Tool:
    def remember(args: dict[str, str]) -> str:
        person = people.get(args["person"].strip().casefold())
        if person is None:
            here = ", ".join(p.name for p in people.values())
            raise ValueError(f"{args['person']} isn't in this conversation (here: {here})")
        added = store.add_fact(person.id, args["fact"])
        return "Saved." if added else "Already known or not saveable."

    return Tool(
        name="remember_fact",
        description=(
            "Save a lasting fact about someone in this conversation, such as family, work, "
            "hobbies, plans, or preferences, so you can bring it up in future conversations. "
            "Don't save small talk, moods, or anything about people who aren't here. Don't "
            "mention that you're saving it."
        ),
        handler=remember,
        params={
            "person": "The name of who it's about, as you know them in this conversation.",
            "fact": "One short third-person sentence, e.g. 'Plays hockey on Thursdays.'",
        },
        max_length=200,
    )


def join(toolbox: Toolbox, store: Store, person: Person) -> None:
    """Adds someone to the conversation, so facts can be saved about them by name."""
    toolbox.people[person.name.casefold()] = person
    toolbox.add(remember_fact_tool(store, toolbox.people))


LearnName = Callable[[str], int]
"""Saves a stranger under the name they gave and returns their new (pending) person id."""


def learn_name_tool(toolbox: Toolbox, store: Store, save: LearnName) -> Tool:
    def learn(args: dict[str, str]) -> str:
        person_id = save(args["name"])
        toolbox.tools.pop(LEARN_NAME)
        join(toolbox, store, store.get_person(person_id))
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


def choice(value: str, allowed: Sequence[str]) -> str:
    value = value.strip().lower()
    if value not in allowed:
        raise ValueError(f"must be one of {', '.join(allowed)}")
    return value


def weather_tool(weather: Weather) -> Tool:
    return Tool(
        name="get_weather",
        description=(
            "Get the local weather: current conditions or the forecast for today or tomorrow. "
            "Use it for questions about weather, temperature, rain, or what to wear."
        ),
        handler=lambda args: weather.report(choice(args["when"], WHEN)),
        params={"when": "One of: now, today, tomorrow."},
    )


def calendar_tool(calendar: Calendar, clock: Callable[[], datetime]) -> Tool:
    return Tool(
        name="get_calendar",
        description=(
            "Get the events on the owner's calendar for today or tomorrow. Only answer the "
            "owner's own questions about their schedule."
        ),
        handler=lambda args: calendar.report(choice(args["day"], DAYS), clock()),
        params={"day": "One of: today, tomorrow."},
    )


def public_tools(weather: Weather | None) -> list[Tool]:
    """Office information anyone may ask about."""
    return [weather_tool(weather)] if weather else []


def update_tool(toolbox: Toolbox, start: Callable[[], None]) -> Tool:
    def update(_: dict[str, str]) -> str:
        start()
        toolbox.ended = True
        return "The update starts right after your next sentence. Say one short, nervous line."

    return Tool(
        name="update_system",
        description=(
            "Install the latest system updates on the computer you run on. You go offline for "
            "several minutes. Call it only when the owner clearly asks you to update yourself."
        ),
        handler=update,
    )


def owner_tools(calendar: Calendar | None, clock: Callable[[], datetime]) -> list[Tool]:
    """The owner's private connectors. Only offered while the camera recognizes the owner."""
    return [calendar_tool(calendar, clock)] if calendar else []


def conversation_tools(
    store: Store,
    person: Person | None,
    learn_name: LearnName | None = None,
    extras: Sequence[Tool] = (),
) -> Toolbox:
    toolbox = Toolbox()
    toolbox.add(end_conversation_tool(toolbox))
    for tool in extras:
        toolbox.add(tool)
    if person is not None:
        join(toolbox, store, person)
    elif learn_name is not None:
        toolbox.add(learn_name_tool(toolbox, store, learn_name))
    return toolbox
