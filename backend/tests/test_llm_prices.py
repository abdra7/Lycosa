"""The list of public prices: what is in it is used exactly, the rest is unknown."""

from datetime import UTC, date, datetime

import pytest

from app.llm import catalog, prices
from app.llm.types import Usage

TUESDAY = datetime(2026, 12, 29, 12, tzinfo=UTC)


def used(prompt=1_000_000, completion=1_000_000, **more) -> Usage:
    return Usage(prompt_tokens=prompt, completion_tokens=completion, **more).with_total()


def test_the_list_can_be_read_and_names_only_known_providers():
    listed = prices.price_list()
    assert isinstance(listed.checked, date) and listed.models
    providers = {p for p, _ in listed.models} | set(listed.same_as) | set(listed.same_as.values())
    assert not [p for p in providers if not catalog.known(p)]


def test_input_cache_and_output_have_their_own_price():
    cost = prices.cost("anthropic", "claude-opus-5-6", used(cached_tokens=400_000), TUESDAY)
    assert cost == pytest.approx(0.6 * 4 + 0.4 * 0.20 + 20)
    written = used(cached_tokens=400_000, cache_write_tokens=100_000)
    cost = prices.cost("anthropic", "claude-opus-5-6", written, TUESDAY)
    assert cost == pytest.approx(0.5 * 4 + 0.1 * 5 + 0.4 * 0.20 + 20)


def test_a_long_input_has_its_own_price():
    short, long = used(100_000, 1000), used(100_001, 1000)
    assert prices.cost("anthropic", "claude-haiku-5-5", short, TUESDAY) == pytest.approx(0.0105)
    assert prices.cost("anthropic", "claude-haiku-5-5", long, TUESDAY) == pytest.approx(
        0.0525, abs=1e-5
    )


def test_a_price_changes_on_its_day():
    before = datetime(2026, 12, 31, 23, 59, tzinfo=UTC)
    after = datetime(2027, 1, 1, tzinfo=UTC)
    assert prices.cost("gemini", "gemini-3.8-flash", used(), before) == pytest.approx(4.5)
    assert prices.cost("gemini", "gemini-3.8-flash", used(), after) == pytest.approx(9.0)


@pytest.mark.parametrize(
    ("moment", "times"),
    [
        (datetime(2026, 12, 29, 1, tzinfo=UTC), 2),
        (datetime(2026, 12, 29, 4, tzinfo=UTC), 1),
        (datetime(2026, 12, 29, 9, 59, tzinfo=UTC), 2),
        (datetime(2027, 1, 2, 9, tzinfo=UTC), 1),  # a Saturday
    ],
)
def test_the_hours_that_cost_double(moment, times):
    cost = prices.cost("deepseek", "deepseek-v4-pro", used(), moment)
    assert cost == pytest.approx((0.66 + 1.98) * times)


def test_thinking_that_only_the_total_counts_is_output():
    usage = Usage(prompt_tokens=1000, completion_tokens=100, total_tokens=1600)
    cost = prices.cost("gemini", "gemini-3.1-flash-lite", usage, TUESDAY)
    assert cost == pytest.approx((1000 * 0.25 + 600 * 1.5) / 1e6)


@pytest.mark.parametrize(
    "model",
    ["claude-sonnet-5", "claude-sonnet-5-20260805", "claude-sonnet-5[1m]", "Claude-Sonnet-5"],
)
def test_one_model_has_several_names(model):
    assert prices.find("claude_subscription", model) == prices.find("anthropic", "claude-sonnet-5")
    assert prices.find("claude_subscription", model) is not None


@pytest.mark.parametrize(
    ("provider", "model"),
    [
        ("openai", "gpt-nobody-knows"),
        ("openai", "claude-sonnet-5"),  # another provider's
        ("claude_subscription", "default"),
        ("groq", "openai/gpt-oss-120b"),  # no price in the list
        ("nobody", "x"),
    ],
)
def test_what_is_not_in_the_list_is_unknown(provider, model):
    assert prices.cost(provider, model, used(), TUESDAY) is None


def test_no_cost_from_a_guess_or_from_nothing():
    model = ("anthropic", "claude-opus-5-6")
    assert prices.cost(*model, used(estimated=True), TUESDAY) is None
    assert prices.cost(*model, Usage(), TUESDAY) is None
    assert prices.cost(*model, Usage(prompt_tokens=5), TUESDAY) is None


def test_the_providers_own_program_and_the_model_that_answered_come_first():
    assert prices.cost("claude_subscription", "default", used(list_cost=0.25), TUESDAY) == 0.25
    answered = used(answered_model="claude-sonnet-5")
    assert prices.cost("claude_subscription", "default", answered, TUESDAY) == pytest.approx(12)
