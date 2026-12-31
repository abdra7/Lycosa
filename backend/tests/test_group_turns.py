"""Who answers in a group of bots (ADR-087). Counted without a model, so every rule of
the plan has its test here."""

import uuid

import pytest

from app.services import group_turns
from app.services.group_turns import Member, Turn

R, D, T, G = (uuid.UUID(int=n) for n in range(1, 5))
NAMES = {R: "Research Bot", D: "Document Q&A", T: "Task Automator", G: "General Chat Bot"}


def group(*stopped, words=None, sums_up=G, names=NAMES):
    words = words or {}
    return [
        Member(i, name, tuple(words.get(i, ())), i == sums_up, i in stopped)
        for i, name in names.items()
    ]


def answers(text, members=None, mode="fitting"):
    return [t.bot for t in group_turns.who_answers(text, members or group(), mode).turns]


# --- by name --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "bots"),
    [
        ("@Research Bot read our notes", [R]),
        ("@research bot and @TASK AUTOMATOR", [R, T]),
        ("first @Task Automator, then @Research Bot, then @Task Automator", [T, R]),  # once
        ("@Document Q&A, what is in it?", [D]),
        ("(@Research  Bot)", [R]),  # two spaces
        ("@Research\u00a0Bot!", [R]),
        ("اسأل @Research Bot عن التقرير", [R]),
        ("و@Research Bot", [R]),  # Arabic writes "and" onto the next word
    ],
)
@pytest.mark.parametrize("mode", ["fitting", "everyone", "mentions"])
def test_only_the_named_bots_answer_in_the_order_of_the_text(text, bots, mode):
    choice = group_turns.who_answers(text, group(), mode)
    assert choice.turns == tuple(Turn(b, "named") for b in bots)


@pytest.mark.parametrize(
    "text",
    [
        "mail to me@research.com",
        "@Research Botany is a book",
        "@ Research Bot",
        "Research Bot said it",
        "@Nobody",
    ],
)
def test_what_is_no_name(text):
    assert group_turns.named(text, group()) == []


def test_names_inside_names_and_in_other_scripts():
    names = {R: "Research", D: "Research Bot", T: "محلل التقارير", G: "محلل"}
    members = group(names=names, sums_up=None)
    assert group_turns.named("@Research Bot", members) == [D]
    assert group_turns.named("@Research, please", members) == [R]
    assert group_turns.named("@Research @Research Bot", members) == [R, D]
    assert group_turns.named("@محلل التقارير ما رأيك؟", members) == [T]
    assert group_turns.named("@محلل، ما رأيك؟", members) == [G]
    # the same letters, written in one piece or in two
    café = group(names={R: "Cafe\u0301"}, sums_up=None)
    assert group_turns.named("@CAFÉ", café) == [R]


def test_a_name_with_signs_is_not_a_pattern():
    members = group(names={R: "C++ (v2).*", D: "Other"}, sums_up=None)
    assert group_turns.named("@C++ (v2).* hi", members) == [R]
    assert group_turns.named("@C++ (v2)xx hi", members) == []


# --- without a name -------------------------------------------------------------------


def test_the_words_of_the_message_choose_and_the_last_one_sums_up():
    words = {R: ("search",), D: ("document", "contract"), T: ("report", "تقرير", "schedule")}
    members = group(words=words)
    assert answers("Plan a weekly report on a schedule from the contract", members) == [D, T, G]
    assert answers("Read the contracts", members) == [D]  # one fits: nothing to sum up
    assert answers("أريد التقارير", members) == [R, D, G]  # another word: the order counts
    assert answers("جهز التقرير الأسبوعي", members) == [T]  # with the article on it
    assert answers("REPORTS, please", members) == [T]


def test_more_words_win_and_the_same_number_goes_by_the_order():
    words = {R: ("a1",), D: ("a1", "b1"), T: ("a1", "b1", "c1")}
    assert answers("a1 b1 c1", group(words=words)) == [D, T, G]
    assert answers("a1", group(words=words)) == [R, D, G]


def test_a_word_of_several_words_counts_as_one():
    words = {R: ("weekly report",), D: ("report",), T: ("weekly", "report")}
    assert group_turns.matches("the weekly report", words[R]) == 1
    assert group_turns.matches("a report, weekly", words[R]) == 0
    assert answers("the weekly report", group(words=words)) == [R, T, G]


def test_without_words_the_order_of_the_group_counts():
    assert answers("Hello") == [R, D, G]
    assert answers("Hello", group(sums_up=None)) == [R, D]
    assert answers("Hello", group(sums_up=R)) == [D, T, R]
    assert [t.why for t in group_turns.who_answers("Hello", group(), "fitting").turns] == [
        "order",
        "order",
        "sums_up",
    ]


def test_two_bots_both_answer_and_the_one_that_sums_up_is_the_second():
    pair = group(names={G: "Sum", R: "Research"})
    assert answers("Hello", pair) == [R, G]
    assert answers("Hello", group(names={R: "Research"}, sums_up=None)) == [R]


def test_the_one_that_sums_up_answers_once_when_its_own_words_fit():
    words = {G: ("summary",), R: ("search",)}
    assert answers("a summary of the search", group(words=words)) == [R, G]
    assert answers("a summary", group(words=words)) == [G]


def test_everyone_in_the_order_and_mentions_nobody():
    assert answers("Hello", mode="everyone") == [R, D, T, G]
    assert answers("Hello", group(sums_up=R), mode="everyone") == [D, T, G, R]
    assert answers("Hello", mode="mentions") == []


def test_the_same_message_always_gives_the_same_bots():
    words = {R: ("report",), T: ("report",)}
    first = answers("a report", group(words=words))
    assert all(answers("a report", group(words=words)) == first for _ in range(20))


# --- switched off, and gone -----------------------------------------------------------


def test_a_stopped_bot_is_left_out_and_named():
    choice = group_turns.who_answers("@Research Bot and @Task Automator", group(R), "fitting")
    assert [t.bot for t in choice.turns] == [T] and choice.left_out == (R,)
    choice = group_turns.who_answers("Hello", group(R), "fitting")
    assert [t.bot for t in choice.turns] == [D, T, G] and choice.left_out == (R,)
    # it wouldn't have answered, so nothing is said about it
    assert group_turns.who_answers("Hello", group(T), "fitting").left_out == ()
    everyone = group_turns.who_answers("Hello", group(R, G), "everyone")
    assert [t.bot for t in everyone.turns] == [D, T] and everyone.left_out == (R, G)
    nobody = group_turns.who_answers("Hello", group(R, D, T, G), "fitting")
    assert nobody.turns == () and set(nobody.left_out) == {R, D, G}


def test_an_empty_group():
    assert group_turns.who_answers("Hello @Research Bot", [], "fitting").turns == ()


# --- bots that ask each other (part D) ------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "asked"),
    [
        ("Done.\n@Task Automator please plan it", [T]),
        ("@task automator: plan it", [T]),
        ("- @Task Automator plan it\n> **@Document Q&A** check it", [T, D]),
        ("I agree with @Task Automator here", []),  # inside a sentence it is only a name
        ("@Research Bot goes on", []),  # itself
        ("```python\n@Task Automator\ndef f(): ...\n```", []),
        ("@Task Automator and @Document Q&A, plan it", [T]),  # the line begins with one
        ("@Nobody plan it", []),
    ],
)
def test_a_line_that_begins_with_a_name_asks_that_bot(answer, asked):
    assert group_turns.asked_by(answer, R, group()) == asked


def test_the_one_that_was_asked_comes_next_and_only_once():
    waiting = [Turn(D, "order"), Turn(T, "order"), Turn(G, "sums_up")]
    after = group_turns.after_asking(waiting, [T, R], stopped=[R])
    assert after == [Turn(T, "asked"), Turn(D, "order"), Turn(G, "sums_up")]
    assert group_turns.after_asking(waiting, []) == waiting
