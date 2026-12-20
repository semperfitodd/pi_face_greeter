import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import pytest

from pi_face_greeter.brain import (
    OFFLINE_LINE,
    REFUSAL_LINE,
    Brain,
    Context,
    build_context,
    camera_note,
    describe_last_seen,
    sentences,
    template_greeting,
)
from pi_face_greeter.config import BrainConfig
from pi_face_greeter.store import Store
from pi_face_greeter.tools import conversation_tools, join

NOW = datetime(2026, 12, 6, 15, 30, tzinfo=UTC)


def text(value: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=value)


def tool_use(name: str, args: object, id: str = "toolu_1") -> SimpleNamespace:
    return SimpleNamespace(type="tool_use", name=name, input=args, id=id)


def response(*blocks: SimpleNamespace, stop: str | None = None) -> SimpleNamespace:
    has_tool = any(b.type == "tool_use" for b in blocks)
    return SimpleNamespace(
        content=list(blocks), stop_reason=stop or ("tool_use" if has_tool else "end_turn")
    )


class FakeStream:
    def __init__(self, result: SimpleNamespace | Exception) -> None:
        self.result = result

    def __enter__(self) -> "FakeStream":
        if isinstance(self.result, Exception):
            raise self.result
        return self

    def __exit__(self, *_: object) -> None:
        pass

    def __iter__(self) -> Iterator[SimpleNamespace]:
        assert not isinstance(self.result, Exception)
        for block in self.result.content:
            if block.type == "text":
                for word in block.text.split(" "):
                    yield SimpleNamespace(type="text", text=word + " ")
            else:
                yield SimpleNamespace(type="content_block_stop")

    def get_final_message(self) -> SimpleNamespace:
        assert not isinstance(self.result, Exception)
        return self.result


@dataclass
class FakeClient:
    replies: list[SimpleNamespace | Exception]
    requests: list[dict[str, Any]] = field(default_factory=list)
    options: list[dict[str, Any]] = field(default_factory=list)

    @property
    def messages(self) -> "FakeClient":
        return self

    def stream(self, **kwargs: Any) -> FakeStream:
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        return FakeStream(self.replies.pop(0))

    def create(self, **kwargs: Any) -> SimpleNamespace:
        self.requests.append(kwargs)
        result = self.replies.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def with_options(self, **kwargs: Any) -> "FakeClient":
        self.options.append(kwargs)
        return self


def api_error() -> anthropic.APIError:
    return anthropic.APIConnectionError(request=httpx2.Request("POST", "https://example.invalid"))


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    with Store.open(tmp_path / "pgf.db") as opened:
        yield opened


def converse(client: FakeClient, store: Store, person_id: int | None = None, **config: Any):
    brain = Brain(BrainConfig(**config), None, client)
    person = store.get_person(person_id) if person_id else None
    context = Context(NOW, person.name if person else None)
    return brain.converse(context, conversation_tools(store, person))


def test_sentences_regroups_stream() -> None:
    deltas = ["Hi Ava", "! Nice to ", "see you. How was", " school? Good"]
    assert list(sentences(deltas)) == ["Hi Ava! Nice to see you.", "How was school?", "Good"]


def test_sentences_keeps_short_fragments_together() -> None:
    assert list(sentences(["Oh. ", "Hi! That is great news."])) == ["Oh. Hi! That is great news."]


def test_describe_last_seen() -> None:
    assert describe_last_seen(NOW - timedelta(minutes=5), NOW).startswith("earlier today")
    assert describe_last_seen(NOW - timedelta(days=1), NOW).startswith("yesterday")
    assert describe_last_seen(NOW - timedelta(days=4), NOW) == "4 days ago"
    assert describe_last_seen(NOW - timedelta(days=40), NOW).startswith("on ")


def test_context_for_stranger_and_known_person(store: Store) -> None:
    ava = store.add_person("Ava")
    store.add_fact(ava.id, "Plays hockey.")
    store.record_visit(ava.id, greeted=True, at=NOW - timedelta(days=2))
    known = build_context(store, ava, NOW, "Hi Ava!").describe()
    assert "talking with Ava" in known
    assert "- Plays hockey." in known
    assert "2 days ago" in known
    assert '"Hi Ava!"' in known
    stranger = build_context(store, None, NOW).describe()
    assert "not someone you recognize" in stranger


def test_reply_streams_sentences_and_keeps_history(store: Store) -> None:
    client = FakeClient([response(text("Hello there. How are you today?"))])
    conversation = converse(client, store)
    assert list(conversation.reply("hi")) == ["Hello there.", "How are you today?"]
    request = client.requests[0]
    assert request["model"] == "claude-haiku-5-5"
    assert request["output_config"] == {"effort": "low"}
    assert request["cache_control"] == {"type": "ephemeral"}
    assert [t["name"] for t in request["tools"]] == ["end_conversation"]
    assert all(t["eager_input_streaming"] for t in request["tools"])
    assert [m["role"] for m in conversation.messages] == ["user", "assistant"]


def test_remember_fact_tool_saves_and_continues(store: Store) -> None:
    ava = store.add_person("Ava")
    client = FakeClient(
        [
            response(
                text("Hockey, nice!"),
                tool_use("remember_fact", {"person": "ava", "fact": "Plays hockey."}),
            ),
            response(text("What position do you play?")),
        ]
    )
    conversation = converse(client, store, ava.id)
    spoken = list(conversation.reply("I play hockey"))
    assert spoken == ["Hockey, nice!", "What position do you play?"]
    assert [f.text for f in store.list_facts(ava.id)] == ["Plays hockey."]
    result = client.requests[1]["messages"][-1]["content"][0]
    assert result == {
        "type": "tool_result",
        "tool_use_id": "toolu_1",
        "content": "Saved.",
        "is_error": False,
    }


def test_invalid_tool_input_is_reported(store: Store) -> None:
    ava = store.add_person("Ava")
    client = FakeClient(
        [
            response(tool_use("remember_fact", {"person": "Ava", "fact": "x", "extra": "y"})),
            response(text("Okay.")),
        ]
    )
    list(converse(client, store, ava.id).reply("hi"))
    result = client.requests[1]["messages"][-1]["content"][0]
    assert result["is_error"] is True
    assert json.loads(result["content"])["INVALID_JSON"]
    assert store.list_facts(ava.id) == []


def test_stranger_has_no_memory_tool(store: Store) -> None:
    client = FakeClient(
        [response(tool_use("remember_fact", {"person": "Ava", "fact": "Likes cats."})), response()]
    )
    list(converse(client, store).reply("I like cats"))
    result = client.requests[1]["messages"][-1]["content"][0]
    assert result["is_error"] is True


def test_end_conversation(store: Store) -> None:
    client = FakeClient([response(text("Bye, see you soon!"), tool_use("end_conversation", {}))])
    conversation = converse(client, store)
    assert list(conversation.reply("bye")) == ["Bye, see you soon!"]
    assert conversation.ended
    assert list(conversation.reply("wait")) == []
    assert len(client.requests) == 1


def test_api_error_speaks_offline_line_and_ends(store: Store) -> None:
    conversation = converse(FakeClient([api_error()]), store)
    assert list(conversation.reply("hi")) == [OFFLINE_LINE]
    assert conversation.ended


def test_no_client_is_offline(store: Store) -> None:
    brain = Brain(BrainConfig(), None)
    assert not brain.online
    conversation = brain.converse(Context(NOW, None), conversation_tools(store, None))
    assert list(conversation.reply("hi")) == [OFFLINE_LINE]


def test_refusal_drops_the_exchange(store: Store) -> None:
    client = FakeClient([response(stop="refusal")])
    conversation = converse(client, store)
    assert list(conversation.reply("something")) == [REFUSAL_LINE]
    assert conversation.messages == []
    assert not conversation.ended


def test_max_tokens_mid_tool_call_drops_the_exchange(store: Store) -> None:
    client = FakeClient([response(tool_use("end_conversation", {}), stop="max_tokens")])
    conversation = converse(client, store)
    list(conversation.reply("hi"))
    assert conversation.messages == []
    assert not conversation.ended


def test_max_turns_ends_conversation(store: Store) -> None:
    client = FakeClient([response(text("One.")), response(text("Two."))])
    conversation = converse(client, store, max_turns=2)
    list(conversation.reply("a"))
    assert not conversation.ended
    list(conversation.reply("b"))
    assert conversation.ended


def test_markdown_is_stripped(store: Store) -> None:
    client = FakeClient([response(text("That is **really** cool."))])
    assert list(converse(client, store).reply("hi")) == ["That is really cool."]


def test_greeting_uses_claude_with_short_timeout() -> None:
    client = FakeClient([response(text("Hey Ava!  How was hockey?"))])
    brain = Brain(BrainConfig(), None, client)
    assert brain.greeting(Context(NOW, "Ava", ("Plays hockey.",))) == "Hey Ava! How was hockey?"
    assert client.options == [{"timeout": 4.0, "max_retries": 0}]
    assert "Plays hockey." in client.requests[0]["system"][1]["text"]


def test_greeting_falls_back_to_template() -> None:
    context = Context(NOW, "Ava")
    assert Brain(BrainConfig(), None).greeting(context) == template_greeting(context)
    brain = Brain(BrainConfig(), None, FakeClient([api_error()]))
    assert brain.greeting(context) == "Hi Ava! How's your day going?"
    stranger = Context(NOW, None)
    assert "What's your name" in Brain(BrainConfig(), None).greeting(stranger)


def test_context_names_the_owner_and_the_office(store: Store) -> None:
    ava = store.add_person("Ava")
    assert "owner" not in build_context(store, ava, NOW).describe()
    store.set_owner(store.add_person("Todd").id)
    described = build_context(store, ava, NOW, office="1 Main St").describe()
    assert "This is Todd's office; Todd is your owner." in described
    assert "The office is at 1 Main St." in described
    assert "talking with Ava" in described


def test_cutting_a_reply_short_keeps_only_what_was_said(store: Store) -> None:
    client = FakeClient(
        [
            response(text("Once upon a time there was a robot. It lived in an office.")),
            response(text("Okay!")),
        ]
    )
    conversation = converse(client, store)
    reply = conversation.reply("tell me a story")
    assert next(reply) == "Once upon a time there was a robot."
    reply.close()
    assert conversation.messages == [
        {"role": "user", "content": "tell me a story"},
        {
            "role": "assistant",
            "content": "Once upon a time there was a robot. [cut off by the user]",
        },
    ]
    assert list(conversation.reply("stop")) == ["Okay!"]
    assert [m["role"] for m in conversation.messages] == ["user", "assistant"] * 2


def test_facts_are_saved_only_about_people_in_the_conversation(store: Store) -> None:
    ava, kai = store.add_person("Ava"), store.add_person("Kai")
    client = FakeClient(
        [
            response(
                tool_use("remember_fact", {"person": "Kai", "fact": "Loves soccer."}),
            ),
            response(text("Cool.")),
        ]
    )
    conversation = converse(client, store, ava.id)
    list(conversation.reply("Kai loves soccer"))
    result = client.requests[1]["messages"][-1]["content"][0]
    assert result["is_error"] is True and "isn't in this conversation" in result["content"]
    join(conversation.toolbox, store, kai)
    client.replies += [
        response(tool_use("remember_fact", {"person": "Kai", "fact": "Loves soccer."})),
        response(text("Nice.")),
    ]
    list(conversation.reply("Kai loves soccer"))
    assert [f.text for f in store.list_facts(kai.id)] == ["Loves soccer."]


def test_camera_notes_lead_the_message(store: Store) -> None:
    kai = store.add_person("Kai")
    store.add_fact(kai.id, "Loves soccer.")
    client = FakeClient([response(text("Hi Kai!"))])
    conversation = converse(client, store)
    list(conversation.reply("look who's here", [camera_note(store, kai, NOW)]))
    message = client.requests[0]["messages"][-1]["content"]
    assert message.startswith("[Kai is now in view, recognized by face.")
    assert "- Loves soccer." in message
    assert message.endswith("]\nlook who's here")
    assert "square brackets" in client.requests[0]["system"][0]["text"]
