"""Conversation with Claude: spoken-style prompts, streaming sentences, and tool calls."""

import logging
import re
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

import anthropic

from pi_face_greeter.config import BrainConfig, Config
from pi_face_greeter.store import Person, Store
from pi_face_greeter.tools import END_CONVERSATION, Toolbox

logger = logging.getLogger(__name__)

MAX_FACTS = 30
MIN_SENTENCE_CHARS = 12
MAX_TOOL_ROUNDS = 4
SENTENCE_END = re.compile(r"(?<=[.!?])[\"')\]]*\s+")
NOT_SPOKEN = re.compile(r"[*_#`~]")

OFFLINE_LINE = "Sorry, I can't reach my brain right now. Let's catch up later."
REFUSAL_LINE = "Let's talk about something else."


def clean_for_speech(text: str) -> str:
    return NOT_SPOKEN.sub("", text)


def sentences(deltas: Iterable[str]) -> Iterator[str]:
    """Regroup streamed text into whole sentences so speech can start early."""
    buffer = ""
    for delta in deltas:
        buffer += delta
        while match := SENTENCE_END.search(buffer, MIN_SENTENCE_CHARS):
            sentence, buffer = buffer[: match.end()].strip(), buffer[match.end() :]
            if sentence:
                yield sentence
    if buffer.strip():
        yield buffer.strip()


def describe_last_seen(last_seen: datetime, now: datetime) -> str:
    last_local, now_local = last_seen.astimezone(), now.astimezone()
    days = (now_local.date() - last_local.date()).days
    clock = last_local.strftime("%-I:%M %p")
    if days == 0:
        return f"earlier today at {clock}"
    if days == 1:
        return f"yesterday at {clock}"
    if days < 14:
        return f"{days} days ago"
    return f"on {last_local.strftime('%B %-d')}"


def remembered(
    name: str, facts: Sequence[str], last_seen: datetime | None, now: datetime
) -> list[str]:
    lines = []
    if last_seen:
        lines.append(f"You last saw {name} {describe_last_seen(last_seen, now)}.")
    if facts:
        lines.append(f"What you remember about {name}:")
        lines.extend(f"- {fact}" for fact in facts)
    return lines


@dataclass(frozen=True)
class Context:
    now: datetime
    person_name: str | None
    facts: tuple[str, ...] = ()
    last_seen: datetime | None = None
    greeting: str | None = None
    """What was already said aloud when they walked in."""
    notes: tuple[str, ...] = ()
    owner: str | None = None
    office: str | None = None
    time_known: bool = True

    def describe(self) -> str:
        if self.time_known:
            lines = [f"It is {self.now.astimezone().strftime('%A, %B %-d, %Y at %-I:%M %p')}."]
        else:
            lines = [
                "Your clock isn't set yet, so you don't know the date or time. Don't mention "
                "either, and say so if asked."
            ]
        if self.owner:
            lines.append(f"This is {self.owner}'s office; {self.owner} is your owner.")
        if self.office:
            lines.append(f"The office is at {self.office}.")
        if self.person_name:
            lines.append(f"You are talking with {self.person_name}, recognized by face.")
            last_seen = self.last_seen if self.time_known else None
            lines.extend(remembered(self.person_name, self.facts, last_seen, self.now))
        else:
            lines.append(
                "The person in front of you is not someone you recognize. Don't guess who "
                "they are; be welcoming."
            )
        if self.greeting:
            lines.append(
                f'You already greeted them out loud: "{self.greeting}". Their reply is next.'
            )
        lines.extend(self.notes)
        return "\n".join(lines)


def remembered_about(store: Store, person: Person, now: datetime) -> list[str]:
    facts = [fact.text for fact in store.list_facts(person.id, limit=MAX_FACTS)]
    last = store.last_visit(person.id)
    return remembered(person.name, facts, last.seen_at if last else None, now)


def camera_note(store: Store, person: Person, now: datetime) -> str:
    """What to tell Claude when the camera recognizes someone partway through a conversation."""
    lines = [
        f"{person.name} is now in view, recognized by face. They may be who you've been "
        "talking with, or they may have just joined.",
        *remembered_about(store, person, now),
    ]
    return "\n".join(lines)


def build_context(
    store: Store,
    person: Person | None,
    now: datetime,
    greeting: str | None = None,
    notes: tuple[str, ...] = (),
    office: str | None = None,
    time_known: bool = True,
) -> Context:
    owner = store.owner()
    context = Context(
        now,
        None,
        greeting=greeting,
        notes=notes,
        owner=owner.name if owner else None,
        office=office,
        time_known=time_known,
    )
    if person is None:
        return context
    facts = tuple(fact.text for fact in store.list_facts(person.id, limit=MAX_FACTS))
    last = store.last_visit(person.id)
    return replace(
        context, person_name=person.name, facts=facts, last_seen=last.seen_at if last else None
    )


def system_prompt(config: BrainConfig) -> str:
    return f"""You are {config.assistant_name}, a friendly robot face on a screen in an office. \
A camera recognizes the people who walk in, and you talk with them out loud.

Everything you write is spoken by a text-to-speech voice, so:
- Write plain conversational sentences. No markdown, lists, emojis, or stage directions.
- Keep each reply to one to three short sentences unless they ask for more.
- Say numbers, dates, and times the way a person would say them.

Be warm, a little playful, and genuinely curious about the people you know. Use what you \
remember about someone naturally, without reciting it. Ask at most one question per reply. \
Many visitors are family members, including children, and friends; keep everything \
friendly and age-appropriate. Never share what you remember about one person with \
someone else.

If you don't know something current, like news or scores, say so briefly instead of \
guessing.

Text in square brackets at the start of a message comes from your camera, not from the \
person speaking. More than one person can be in a conversation. You have one microphone and \
can't tell voices apart, so work out who is speaking from context, and ask if it matters. \
When someone new joins, welcome them by name in a few words.

The owner's private tools, like their calendar, are only given to you while the camera \
recognizes the owner's face. If someone asks about the owner's schedule or other private \
matters and you don't have the tool, say you can only share that with the owner, in person. \
Even when you have it, only share the owner's private details when the owner asks."""


def template_greeting(context: Context) -> str:
    if context.person_name is None:
        return "Hi there! I don't think we've met. What's your name?"
    return f"Hi {context.person_name}! How's your day going?"


@dataclass
class Conversation:
    client: Any
    config: BrainConfig
    context: Context
    toolbox: Toolbox
    messages: list[dict[str, Any]] = field(default_factory=list)
    turns: int = 0

    @property
    def ended(self) -> bool:
        return self.toolbox.ended

    def _end(self) -> None:
        self.toolbox.ended = True

    def _request(self) -> dict[str, Any]:
        return {
            "model": self.config.model,
            "max_tokens": self.config.max_tokens,
            "system": [
                {"type": "text", "text": system_prompt(self.config)},
                {"type": "text", "text": self.context.describe()},
            ],
            "messages": self.messages,
            "tools": self.toolbox.schemas(),
            "output_config": {"effort": self.config.effort},
            "cache_control": {"type": "ephemeral"},
        }

    def reply(
        self,
        user_text: str,
        notes: Sequence[str] = (),
        cut_off: Callable[[], bool] = lambda: False,
    ) -> Iterator[str]:
        """Speakable sentences answering `user_text`; tools run in between.

        `notes` from the camera go in front of what was heard. Closing it early, or `cut_off`
        turning true (the user spoke up first), keeps only what was actually said.
        """
        user_text = "".join(f"[{note}]\n" for note in notes) + user_text
        start = len(self.messages)
        said: list[str] = []
        answer = self._answer(user_text)
        try:
            for sentence in answer:
                if cut_off():
                    self._keep_said(start, user_text, said)
                    return
                said.append(sentence)
                yield sentence
        except GeneratorExit:
            self._keep_said(start, user_text, said)
            raise
        finally:
            answer.close()

    def _keep_said(self, start: int, user_text: str, said: list[str]) -> None:
        if len(self.messages) > start:
            del self.messages[start:]
            self.messages += [
                {"role": "user", "content": user_text},
                {"role": "assistant", "content": " ".join([*said, "[cut off by the user]"])},
            ]

    def _answer(self, user_text: str) -> Iterator[str]:
        if self.ended:
            return
        if self.client is None:
            self._end()
            yield OFFLINE_LINE
            return
        start = len(self.messages)
        self.messages.append({"role": "user", "content": user_text})
        self.turns += 1
        for _ in range(MAX_TOOL_ROUNDS):
            try:
                with self.client.messages.stream(**self._request()) as stream:
                    yield from sentences(
                        clean_for_speech(event.text) for event in stream if event.type == "text"
                    )
                    response = stream.get_final_message()
            except (anthropic.APIError, ValueError) as exc:
                logger.error("Claude request failed: %s", exc)
                self._end()
                yield OFFLINE_LINE
                return
            self.messages.append({"role": "assistant", "content": response.content})
            if response.stop_reason == "refusal":
                del self.messages[start:]
                yield REFUSAL_LINE
                return
            tool_uses = [block for block in response.content if block.type == "tool_use"]
            if response.stop_reason == "max_tokens" and tool_uses:
                del self.messages[start:]
                break
            if not tool_uses:
                break
            results = []
            for block in tool_uses:
                content, is_error = self.toolbox.run(block.name, block.input)
                logger.info("Tool %s(%s) -> %s", block.name, block.input, content)
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": content,
                        "is_error": is_error,
                    }
                )
            if any(block.name == END_CONVERSATION for block in tool_uses):
                break
            self.messages.append({"role": "user", "content": results})
        else:
            del self.messages[start:]
        if self.turns >= self.config.max_turns:
            self._end()


class Brain:
    def __init__(self, config: BrainConfig, api_key: str | None, client: Any = None) -> None:
        self.config = config
        if client is None and api_key:
            client = anthropic.Anthropic(
                api_key=api_key, timeout=config.timeout_seconds, max_retries=1
            )
        self._client = client

    @property
    def online(self) -> bool:
        return self._client is not None

    def converse(self, context: Context, toolbox: Toolbox) -> Conversation:
        return Conversation(self._client, self.config, context, toolbox)

    def greeting(self, context: Context) -> str:
        """A short personal greeting, or a template one if Claude is slow or unreachable."""
        if self._client is None:
            return template_greeting(context)
        ask = (
            "They just walked in. Greet them now with one short spoken line, by name if you "
            "know it, ending with a question. If you remember something about them, you may "
            "ask about it."
            if context.person_name
            else "Someone you don't recognize just walked in. Greet them with one short "
            "spoken line and ask their name."
        )
        try:
            response = self._client.with_options(
                timeout=self.config.greeting_timeout_seconds, max_retries=0
            ).messages.create(
                model=self.config.model,
                max_tokens=self.config.max_tokens,
                system=[
                    {"type": "text", "text": system_prompt(self.config)},
                    {"type": "text", "text": replace(context, greeting=None).describe()},
                ],
                messages=[{"role": "user", "content": ask}],
                output_config={"effort": "low"},
            )
        except anthropic.APIError as exc:
            logger.warning("Greeting fell back to template: %s", exc)
            return template_greeting(context)
        if response.stop_reason == "refusal":
            return template_greeting(context)
        text = " ".join(b.text for b in response.content if b.type == "text")
        text = clean_for_speech(" ".join(text.split()))
        return text or template_greeting(context)


def build_brain(config: Config) -> Brain:
    key = config.secrets.anthropic_api_key
    return Brain(config.brain, key.get_secret_value() if key else None)
