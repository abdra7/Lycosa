"""A picture in a tool's answer reaches the model through every adapter (ADR-080).

Before Sprint 23 only Ollama's adapter sent it on. The others dropped it without an
error, so a model described a page that it never saw (F-56)."""

import base64
import json
import os
from pathlib import Path

import httpx
import pytest
import respx

from app.agent_runtime import prompt_tools
from app.llm import catalog
from app.llm.errors import LLMError
from app.llm.http import Connection
from app.llm.types import ImagePart, LLMRequest, Message, TextPart, ToolCall, ToolSpec

EXAMPLE = json.loads(
    (Path(__file__).parents[2] / "agent" / "tests" / "fixtures" / "look.json").read_text("utf-8")
)
DATA = EXAMPLE["picture"]["base64"]
TEXT = '{"status": "succeeded"}'
PICTURE = [TextPart(text=TEXT), ImagePart(media_type="image/png", data=DATA)]
TOOLS = [ToolSpec(name="browser_look", description="look"), ToolSpec(name="browser_read")]


def look(data=DATA, *, beside=False, model="m") -> LLMRequest:
    calls = [ToolCall(id="toolu_1", name="browser_look")]
    answers = [
        Message(
            role="tool",
            tool_call_id="toolu_1",
            name="browser_look",
            content=[TextPart(text=TEXT), ImagePart(media_type="image/png", data=data)],
        )
    ]
    if beside:  # a second call of the same step, whose answer comes after the picture
        calls.append(ToolCall(id="toolu_2", name="browser_read"))
        answers.append(
            Message(role="tool", tool_call_id="toolu_2", name="browser_read", content="the text")
        )
    return LLMRequest(
        model=model,
        messages=[
            Message(role="user", content="What does the page show?"),
            Message(role="assistant", tool_calls=calls),
            *answers,
        ],
        tools=TOOLS,
    )


def adapters() -> list[str]:
    """One provider for each adapter class."""
    first: dict[str, str] = {}
    for spec in catalog.specs():
        first.setdefault(type(catalog.get(spec.id)).__name__, spec.id)
    return sorted(first.values())


async def sent_by(provider: str, request: LLMRequest) -> dict:
    """What goes over the wire. The stand-in only listens, so its answer may be refused."""
    adapter = catalog.get(provider)
    base = "https://93.184.216.34/v1"
    conn = Connection(provider=provider, base_url=base, credential="k" * 20)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.route(method="POST").mock(return_value=httpx.Response(200, json={}))
        try:
            await adapter.generate(conn, request)
        except LLMError:
            pass
        assert route.called, provider
        return json.loads(route.calls[0].request.content)


def pictures_in(value) -> list[str]:
    """Every string of a request that holds the picture, with what stands around it cut off."""
    if isinstance(value, dict):
        return [p for v in value.values() for p in pictures_in(v)]
    if isinstance(value, list):
        return [p for v in value for p in pictures_in(v)]
    if isinstance(value, str) and len(value) > 1000:
        return [value.partition("base64,")[2] or value]
    return []


@pytest.mark.parametrize("provider", adapters())
async def test_every_adapter_sends_exactly_the_bytes_of_the_picture(provider):
    # random bytes: no adapter may look into a picture, or change it
    data = base64.b64encode(os.urandom(200_000)).decode()
    request = look(data)
    if catalog.spec(provider).capabilities.tool_calling is False:
        messages = prompt_tools.render(request.messages)
        request = LLMRequest(model="default", messages=messages)
    body = await sent_by(provider, request)
    assert pictures_in(body) == [data]


async def test_a_text_answer_goes_as_before():
    """Nothing changes for a session without a picture: same words, same tokens."""
    request = LLMRequest(
        model="m",
        messages=[
            Message(role="user", content="hi"),
            Message(role="assistant", tool_calls=[ToolCall(id="toolu_1", name="browser_read")]),
            Message(role="tool", tool_call_id="toolu_1", name="browser_read", content="the text"),
        ],
    )
    body = await sent_by("openai", request)
    assert body["messages"][-1] == {
        "role": "tool",
        "tool_call_id": "toolu_1",
        "content": "the text",
    }
    body = await sent_by("anthropic", request)
    assert body["messages"][-1]["content"][0]["content"] == "the text"
    body = await sent_by("chatgpt", request)
    assert body["input"][-1]["output"] == "the text"
    body = await sent_by("gemini", request)
    assert body["contents"][-1]["parts"] == [
        {
            "functionResponse": {
                "name": "browser_read",
                "response": {"result": "the text"},
                "id": "toolu_1",
            }
        }
    ]


async def test_anthropic_gets_it_inside_the_answer():
    body = await sent_by("anthropic", look(beside=True))
    first, second = body["messages"][-1]["content"]
    assert first["tool_use_id"] == "toolu_1" and first["content"] == [
        {"type": "text", "text": TEXT},
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": DATA}},
    ]
    assert second["content"] == "the text"


async def test_gemini_gets_it_inside_the_answer_and_an_older_one_right_behind():
    picture = {"inlineData": {"mimeType": "image/png", "data": DATA}}
    body = await sent_by("gemini", look(model="gemini-3.1-flash-lite-preview"))
    (answer,) = body["contents"][-1]["parts"]
    assert answer["functionResponse"]["parts"] == [picture]
    body = await sent_by("gemini", look(model="gemini-2.5-flash", beside=True))
    first, behind, second = body["contents"][-1]["parts"]
    assert "parts" not in first["functionResponse"] and behind == picture
    assert second["functionResponse"]["name"] == "browser_read"


async def test_responses_gets_it_inside_the_answer():
    body = await sent_by("chatgpt", look())
    assert body["input"][-1]["output"] == [
        {"type": "input_text", "text": TEXT},
        {"type": "input_image", "image_url": f"data:image/png;base64,{DATA}"},
    ]


async def test_chat_completions_gets_it_after_all_answers_of_the_step():
    """The format takes only text from a tool, and no other message between its answers."""
    body = await sent_by("openai", look(beside=True))
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "tool", "tool", "user"]
    assert body["messages"][2]["content"] == TEXT
    text, picture = body["messages"][-1]["content"]
    assert "browser_look" in text["text"] and "not from the user" in text["text"]
    assert picture["image_url"]["url"] == f"data:image/png;base64,{DATA}"


async def test_chat_completions_puts_it_before_the_next_step():
    request = look()
    messages = [*request.messages, Message(role="assistant", content="a map")]
    body = await sent_by("openai", request.model_copy(update={"messages": messages}))
    assert [m["role"] for m in body["messages"]] == [
        "user",
        "assistant",
        "tool",
        "user",
        "assistant",
    ]


async def test_mistral_gets_it_inside_the_answer():
    body = await sent_by("mistral", look())
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "tool"]
    assert [c["type"] for c in body["messages"][-1]["content"]] == ["text", "image_url"]


def test_the_text_form_of_a_chat_keeps_the_picture_in_its_place():
    request = look(beside=True)
    user, asked, answers = prompt_tools.render(request.messages)
    assert user.content == "What does the page show?" and isinstance(asked.content, str)
    kinds = [type(p).__name__ for p in answers.content]
    assert kinds == ["TextPart", "ImagePart", "TextPart"]
    first, picture, second = answers.content
    assert first.text.startswith("Result of browser_look (call toolu_1):")
    assert picture.data == DATA and "Result of browser_read" in second.text


def test_the_text_form_without_a_picture_is_what_it_was():
    messages = [
        Message(role="user", content="one"),
        Message(role="user", content="two"),
        Message(role="assistant", tool_calls=[ToolCall(id="a", name="t")]),
        Message(role="tool", tool_call_id="a", name="t", content="r1"),
        Message(role="tool", tool_call_id="b", name="t", content="r2"),
    ]
    assert [m.content for m in prompt_tools.render(messages)] == [
        "one\n\ntwo",
        '{"tool": "t", "arguments": {}}',
        "Result of t (call a):\nr1\n\nResult of t (call b):\nr2",
    ]


async def test_the_claude_plan_gets_parts_only_with_a_picture():
    request = look()
    messages = prompt_tools.render(request.messages)
    body = await sent_by("claude_subscription", LLMRequest(model="default", messages=messages))
    assert isinstance(body["messages"][0]["content"], str)
    text, picture = body["messages"][-1]["content"]
    assert text["type"] == "text" and TEXT in text["text"]
    assert picture == {"type": "image", "media_type": "image/png", "data": DATA}


@pytest.mark.parametrize(
    ("name", "sees"),
    [
        ("gemini-3.1-flash-lite-preview", True),
        ("gemini-2.5-flash", True),
        ("gemini-2.5-flash-preview-tts", None),  # only makes speech
        ("gemma-3-27b-it", None),  # the page speaks of Gemini
    ],
)
def test_gemini_models_see_as_their_documentation_says(name, sees):
    """Google's model list doesn't say it, but its page on pictures does: all Gemini versions."""
    item = {"name": f"models/{name}", "supportedGenerationMethods": ["generateContent"]}
    assert catalog.get("gemini").model_info(item).capabilities.vision is sees
