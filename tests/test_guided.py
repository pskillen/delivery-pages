"""Guided asks: questions, revisions, answers and what counts as permission."""

import copy
import re
import types
from datetime import UTC, datetime

import pytest

from delivery_pages import changes, changes_guided, guided, questions, results, rules, show, store, yamltext
from delivery_pages.model import Answer, Ask, Delivery, Question
from delivery_pages.rules import problems
from delivery_pages.store import Refused

LIGHTS = """\
Do the lights come on? [Front, Back]
Does the gate stick? (expect no)
How many lamps are lit? (number 0 to 60, expect 1 or more)
How bright is it by the door? (number lux, suggest near 40)
What colour is the porch? (pick: Red, Green; expect Red)
What does the label say? (text)
"""
EARLY = "2025-04-02T10:00:00Z"  # Before anything that a command records.
MERGE = "Merge PR 12 into main and deploy it to the test site? (ok)"


@pytest.fixture
def ask(record, delivery, monkeypatch):
    """Makes a guided ask by the command. `on` is a revision."""

    def make(name="lights", text=LIGHTS, on="2.0", *more):
        (record.parent / "questions.txt").write_text(text)
        if on and all(r.id != on for r in store.read(record).revisions):
            delivery.ok("revision", on, "New lamps", "--on", "The shed", "--look", "On the door")
        about = ("--revision", on) if on else ()
        return delivery.ok("ask", name, f"Try the {name}", "--questions", "questions.txt", *about, *more)

    return make


def the(record, name="lights"):
    return next(a for a in store.read(record).asks if a.id == name)


def results_file(record):
    return (record.parent / "test-results.md").read_text()


def from_page(record, *answers, at="2030-04-02T10:00:00Z"):
    """Records answers as the page does: each is (ask, question, row, value) or a whole answer."""
    d = store.read(record)
    given, seals = [], []
    for one in answers:
        if not isinstance(one, Answer):
            name, q, row, value = one
            about = next(a for a in d.asks if a.id == name)
            missed = {"missed": value} if value in ("skipped", "unsure") else {"value": value}
            one = Answer(at=at, by="page", ask=name, q=q, row=row, revision=about.revision, **missed)
        asked = next((a for a in d.asks if a.id == one.ask), None)
        question = next((q for q in asked.questions if q.id == one.q), None) if asked else None
        given.append(one)
        seals.append(guided.seal(question) if question else None)
    outcomes = []
    store.update(record, lambda data: outcomes.extend(changes_guided.record(data, given, seals)) or "", stamp=False)
    return outcomes


# --- Reading questions -------------------------------------------------------------------------------------------


def test_questions_as_an_agent_types_them():
    assert questions.read(f'\n{LIGHTS}\n  {MERGE}  \nIs it "quiet" (at night)? [One, Two Three]\n') == [
        {"id": "q1", "text": "Do the lights come on?", "rows": ["Front", "Back"]},
        {"id": "q2", "text": "Does the gate stick?", "expect": "no"},
        {"id": "q3", "text": "How many lamps are lit?", "type": "number", "min": 0, "max": 60, "expect": "1 or more"},
        {"id": "q4", "text": "How bright is it by the door?", "type": "number", "unit": "lux", "suggest": "near 40"},
        {"id": "q5", "text": "What colour is the porch?", "pick": ["Red", "Green"], "expect": "Red"},
        {"id": "q6", "text": "What does the label say?", "type": "text"},
        {"id": "q7", "text": "Merge PR 12 into main and deploy it to the test site?", "type": "ok"},
        {"id": "q8", "text": 'Is it "quiet" (at night)?', "rows": ["One", "Two Three"]},
    ]


@pytest.mark.parametrize(
    ("line", "kept"),
    [
        ("Trim? (number -3.5 to 3.5 dB)", {"type": "number", "min": -3.5, "max": 3.5, "unit": "dB"}),
        ("Trim? (number)", {"type": "number"}),
        ("Lit? [Front] (expect no)", {"rows": ["Front"], "expect": "no"}),
        ("Which? (pick: A (left), B)", {"pick": ["A (left)", "B"]}),
        ("Lit? (expect yes)", {"expect": "yes"}),
    ],
)
def test_other_ways_to_type_a_question(line, kept):
    [question] = questions.read(line)
    assert {k: v for k, v in question.items() if k not in ("id", "text")} == kept


@pytest.mark.parametrize(
    ("line", "says"),
    [
        ("Is it lit (enough)", "isn't clear at `enough`"),
        ("How many? (number up to 5)", "isn't clear at `number up to 5`"),
        ("How many? (number, expect)", "isn't clear at `expect`"),
        ("How many? (number, expect 1, expect 2)", "isn't clear at `expect 2`"),
        ("Which? (pick: A,, B)", "an empty place among the choices"),
        ("Lit? [Front, ]", "an empty place among the rows"),
        ("Lit? (expect no) [Front]", "one bracket too many"),
        ("Lit?)", "a `)` has no `(`"),
        ("(ok)", "no question in it"),
        ("Lit? (maybe)", "isn't clear at `maybe`"),
    ],
)
def test_a_line_that_cannot_be_read(line, says):
    with pytest.raises(Refused) as refused:
        questions.read(f"Is it lit?\n\n{line}\n")
    said = str(refused.value)
    assert said.startswith("questions, line 3: ")
    assert says in said
    for how in ("(number)", "(pick: A, B)", "(text)", "(ok)"):
        assert how in said


def test_no_questions_at_all(record, delivery, monkeypatch):
    (record.parent / "none.txt").write_text("\n")
    assert "there are no questions" in delivery.refused("ask", "a", "A", "--questions", "none.txt")
    assert "can't read" in delivery.refused("ask", "a", "A", "--questions", "gone.txt")
    (record.parent / "rows.txt").write_text("How many bars? [Front, Back] (number)\n")
    said = delivery.refused("ask", "a", "A", "--questions", "rows.txt")
    assert "question q1: only a yes-or-no question takes rows. Ask one question per row" in said
    assert "--setup is for an ask with --questions" in delivery.refused("ask", "a", "A", "--setup", "x")
    assert "--revision is for" in delivery.refused("ask", "a", "A", "--revision", "x")


def test_questions_from_standard_input(record, delivery, monkeypatch):
    import io

    monkeypatch.setattr("sys.stdin", types.SimpleNamespace(buffer=io.BytesIO(b"Is it lit?\n")))
    said = delivery.ok("ask", "a", "Try it", "--questions", "-")
    assert said == "ask a is open on step a, with 1 question to give (q1)"


# --- The rules ---------------------------------------------------------------------------------------------------


@pytest.fixture
def tested(garden):
    """A record with every type of question, some with answers, as somebody might write it by hand."""
    at = {"at": "2030-04-02T10:00:00Z", "by": "page"}
    garden["revisions"] = [{"id": "1.0", "title": "Old lamps"}, {"id": "2.0", "title": "New lamps", "on": "The shed"}]
    asked = questions.read(LIGHTS + MERGE)
    asked[6]["seal"] = guided.seal(Question.of(asked[6]))
    garden["asks"][0] |= {"revision": "2.0", "setup": "Wait until dark", "questions": asked}
    garden["answers"] = [
        {"ask": "herbs", "q": "q1", "row": "Front", "revision": "2.0", "value": "yes"} | at,
        {"ask": "herbs", "q": "q3", "revision": "2.0", "value": 7, "note": "One flickers"} | at,
        {"ask": "herbs", "q": "q5", "revision": "2.0", "missed": "skipped"} | at,
        {"ask": "herbs", "q": "q7", "revision": "2.0", "value": "yes"} | at,
        {"revision": "2.0", "note": "The door squeaks"} | at,
    ]
    return garden


def test_the_tested_example_is_valid(tested):
    assert problems(tested) == []


def change(data, path, value):
    *way, last = [int(part) if part.isdigit() else part for part in path.split(".")]
    for part in way:
        data = data[part]
    if value is None:
        del data[last]
    else:
        data[last] = value


Q = "asks.0.questions"


@pytest.mark.parametrize(
    ("path", "value", "says"),
    [
        (Q, [], "`questions` is empty"),
        (Q, None, "`setup` is only for an ask with questions"),
        ("asks.0.recommend", "Yes", "has no `recommend`"),
        (f"{Q}.1.id", "q1", "question q1: this id is already used"),
        (f"{Q}.0.rows", list("abcdefg"), "it has 7 rows and the most is 6"),
        (f"{Q}.0.rows", ["Front", "front"], "a name of its own"),
        (f"{Q}.0.rows", ["Front", "?"], "a name of its own"),
        (f"{Q}.4.type", "text", "a question with choices to pick from has no `type`"),
        (f"{Q}.4.pick", ["Red"], "a pick has 2 to 6 choices, not 1"),
        (f"{Q}.4.pick", ["Red", *"abcdef"], "a pick has 2 to 6 choices, not 7"),
        (f"{Q}.4.pick", ["Red", "something else"], "a pick always offers"),
        (f"{Q}.1.unit", "dB", "only a number has `unit`"),
        (f"{Q}.5.min", 0, "only a number has `unit`"),
        (f"{Q}.5.max", 3, "only a number has `unit`"),
        (f"{Q}.1.suggest", "yes", "can have a `suggest`"),
        (f"{Q}.2.min", 60, "`max` must be more"),
        (f"{Q}.2.min", "0", "must be a number"),
        (f"{Q}.2.max", float("nan"), "must be a number"),
        (f"{Q}.1.expect", "maybe", "a yes-or-no question can't expect 'maybe'"),
        (f"{Q}.4.expect", "Blue", "which isn't one of the choices"),
        (f"{Q}.2.expect", "lots", "Write it like 5, 1 or more"),
        (f"{Q}.2.expect", "5 to 1", "Write it like 5, 1 or more"),
        (f"{Q}.2.expect", "61 or more", "outside 0 to 60"),
        (f"{Q}.2.expect", "-1 or less", "outside 0 to 60"),
        (f"{Q}.1.type", "yes-no", "Use one of: number, text, ok"),
        (f"{Q}.2.rows", ["Front"], "question q3: only a yes-or-no question takes rows"),
        (f"{Q}.4.rows", ["Front"], "question q5: only a yes-or-no question takes rows"),
        (f"{Q}.5.rows", ["Front"], "question q6: only a yes-or-no question takes rows"),
        (f"{Q}.6.rows", ["Test site"], "an (ok) takes no rows"),
        (f"{Q}.6.expect", "yes", "an (ok) expects nothing"),
        ("revisions.0.id", "2.0", "revision 2.0: this id is already used"),
        ("revisions.0.title", None, "`title` is missing"),
        ("revisions.0.by", "agent", "Use one of: page"),
        ("asks.0.revision", "3.0", "there is no revision called 3.0. Known: 1.0, 2.0"),
        ("answers.0.revision", "3.0", "the answer to herbs q1.front on 3.0: there is no revision called 3.0"),
        ("asks.0.again", [], "`again` names nothing"),
        ("asks.0.again", ["q9"], "`again` names q9"),
        ("asks.0.again", ["q1"], "`again` names q1"),
        ("asks.0.again", ["q7"], "q7 is an (ok), which is never carried"),
        ("answers.0.row", None, "it needs one of these rows: Front, Back"),
        ("answers.0.row", "Side", "it needs one of these rows: Front, Back"),
        ("answers.1.row", "Front", "the question has no rows"),
        ("answers.0.value", None, "it needs either a value"),
        ("answers.0.missed", "skipped", "it needs either a value"),
        ("answers.0.missed", "later", "Use one of: skipped, unsure"),
        ("answers.0.value", "maybe", "must be yes or no"),
        ("answers.0.value", True, "must be text"),
        ("answers.1.value", "7", "must be a number"),
        ("answers.1.value", 61, "must be from 0 to 60"),
        ("answers.1.value", -1, "must be from 0 to 60"),
        ("answers.3.value", "ok", "must be yes or no"),
        ("answers.0.ask", "thyme", "no ask with questions is called thyme"),
        ("answers.0.ask", None, "no ask with questions is called None"),
        ("answers.0.q", "q9", "ask herbs has no question q9"),
        ("answers.0.read", "2030-04-02T10:00Z", "Remove `read`"),
        ("answers.0.by", None, "`by` is missing"),
        ("answers.0.by", "owner", "Use one of: page, agent"),
        ("answers.4.note", None, "it says nothing"),
        ("answers.4.value", "yes", "go with a question"),
        ("answers.4.ask", "thyme", "the note on 2.0: no ask with questions is called thyme"),
        ("asks.0.state", "answered", "have `state: answered` and an `answer` together"),
    ],
)
def test_what_a_guided_ask_cannot_be(tested, path, value, says):
    change(tested, path, value)
    assert any(says in p for p in problems(tested)), problems(tested)


@pytest.mark.parametrize("value", ["Blue", 3])
def test_a_pick_or_text_of_another_kind(tested, value):
    tested["answers"][2] = tested["answers"][2] | {"value": value}
    del tested["answers"][2]["missed"]
    assert any("must be" in p for p in problems(tested))
    tested["answers"][2]["value"] = "Something else"
    assert problems(tested) == []


def test_one_answer_for_each_row_and_revision(tested):
    tested["answers"].append(tested["answers"][0] | {"value": "no"})
    assert "it is there twice" in problems(tested)[0]
    tested["answers"][-1]["revision"] = "1.0"
    assert problems(tested) == []
    tested["answers"].append(dict(tested["answers"][4]))
    assert "the note on 2.0: it is there twice" in problems(tested)[0]


def test_an_ask_without_a_revision_has_answers_without_one(tested):
    del tested["asks"][0]["revision"]
    assert ["isn't about a revision" in p for p in problems(tested)] == [True] * 4
    for answer in tested["answers"][:4]:
        del answer["revision"]
    assert problems(tested) == []


@pytest.mark.parametrize(
    ("text", "allowed"),
    [
        ("Merge PR 12 into main?", True),
        ("Push the new lamps to the test site?", True),
        ("Releasing 2.1.0 to the shed, OK?", True),
        ("Shall I push the new lamps to the test site?", False),
        ("Is it warm after the release of 2.1.0?", False),
        ("Release 2.1.0?", True),
        ("Deploy it to the test site?", True),
        ("Merge it?", False),
        ("Can I push now?", False),
        ("Do the lights come on?", False),
        ("Merge PR 12 and delete the old photos?", False),
        ("Shall I buy the lamps and release 2.1.0?", False),
        ("Release 2.1.0, then reset the lamps and format their storage?", False),
        ("Release 2.1.0, then format its storage?", False),
        ("Release 2.1.0 and reset the lamps?", False),
        ("Merge PR 12 and remove the old lamps?", False),
        ("Deploy it to the test site and drop the old tables?", False),
        ("Deploy 2.1.0, overwriting the shed?", False),
        ("Release 2.1.0 and make the payment?", False),
        ("Release 2.1.0 with its new information panel?", True),
    ],
)
def test_an_ok_names_its_action_and_target(tested, text, allowed):
    del tested["answers"][3]
    question = tested["asks"][0]["questions"][6]
    question["text"] = text
    assert bool(problems(tested)) != allowed, problems(tested)
    del question["type"]
    assert problems(tested) == []


def complete(data):
    at = {"revision": "2.0", "at": "2030-04-02T10:00:00Z", "by": "page"}
    data["answers"] += [
        {"ask": "herbs", "q": "q1", "row": "Back", "value": "no"} | at,
        {"ask": "herbs", "q": "q2", "missed": "unsure"} | at,
        {"ask": "herbs", "q": "q4", "value": 12.5} | at,
        {"ask": "herbs", "q": "q6", "value": "Shed"} | at,
    ]


SUMMARY = "2 as expected, 1 not, 2 noted, 1 not sure, 1 skipped, 1 OK given"


def test_an_ask_is_answered_when_every_row_is(tested):
    tested["asks"][0] |= {"state": "answered", "answer": SUMMARY}
    tested["steps"][1]["status"] = "done"
    assert "Still to come: q1.back, q2, q4, q6" in problems(tested)[0]
    complete(tested)
    assert problems(tested) == []
    tested["asks"][0] |= {"state": "open"}
    del tested["asks"][0]["answer"]
    tested["steps"][1]["status"] = "needs-you"
    assert "every question has its answer, so it is answered" in problems(tested)[0]


def test_only_what_is_asked_again_has_to_be_answered(tested):
    tested["asks"][0]["again"] = ["q1.front", "q3"]
    assert "so it is answered" in problems(tested)[0]


def test_a_withdrawn_ask_may_have_any_answers(tested):
    tested["asks"][0]["state"] = "withdrawn"
    tested["steps"][1]["status"] = "todo"
    assert problems(tested) == []


def test_the_answer_of_a_guided_ask_is_worked_out(tested):
    complete(tested)
    tested["asks"][0] |= {"state": "answered", "answer": "Yes, merge it all"}
    tested["steps"][1]["status"] = "done"
    assert problems(tested) == [
        f"ask herbs: its `answer` is worked out from the answers to its questions. Write: {SUMMARY}"
    ]


def test_nothing_is_finished_while_results_are_unread(tested):
    complete(tested)
    tested["asks"][0] |= {"state": "answered", "answer": SUMMARY}
    tested |= {"finished": "2030-05-01T10:00Z", "docs": [], "steps": tested["steps"][:2]}
    tested["steps"][1]["status"] = "done"
    assert "nobody has read: ask herbs, something noticed" in problems(tested)[0]
    tested["asks"][0]["read"] = "2030-04-03T10:00Z"
    assert "nobody has read: something noticed" in problems(tested)[0]
    tested["answers"][4]["read"] = "2030-04-03T10:00Z"
    assert problems(tested) == []


@pytest.mark.parametrize("field", ["text", "type", "unit"])
def test_a_question_with_an_answer_keeps_its_words(record, delivery, ask, field):
    ask()
    delivery.ok("answer", "lights", "q4=40")
    text = record.read_text()
    old, new = {
        "text": ("How bright is it by the door?", "How loud is it by the door?"),
        "type": ("type: number, unit: lux", "type: text"),
        "unit": ("unit: lux", "unit: dB"),
    }[field]
    record.write_text(text.replace(old, new).replace("value: 40", "value: '40'" if field == "type" else "value: 40"))
    assert "its text, type and unit can't change" in delivery.refused("check")
    record.write_text(text.replace("Does the gate stick?", "Does the door stick?"))
    delivery.ok("check")


# --- What counts as an OK ----------------------------------------------------------------------------------------


def is_shown_as_ok(record):
    """Whether anything that shows results says there is permission, on any revision."""
    d = store.read(record)
    file = results.text(d)
    if any(re.search("^OK ", results.text(d, r.id), re.MULTILINE) for r in d.revisions):
        return True
    return any(
        (
            re.search(r"^OK ", file, re.MULTILINE),
            "OK given" in file + show.text(d) + show.markdown(d) + "".join(a.answer or "" for a in d.asks),
            "Yes, go ahead" in file.replace("this no longer counts", "") and "NOT PERMISSION" not in file,
        )
    )


def test_an_ok_from_the_page(record, ask):
    ask(text=f"Do the lights come on?\n{MERGE}")
    from_page(record, ("lights", "q1", None, "yes"))
    assert not is_shown_as_ok(record)
    from_page(record, ("lights", "q2", None, "no"))
    assert not is_shown_as_ok(record)
    assert "REFUSED q2 Merge PR 12 into main and deploy it to the test site? No" in results_file(record)
    from_page(record, ("lights", "q2", None, "yes"), at="2030-04-02T11:00:00Z")
    assert is_shown_as_ok(record)
    assert "\nOK q2 Merge PR 12 into main and deploy it to the test site? Yes, go ahead\n" in results_file(record)


@pytest.mark.parametrize("value", ["no", "skipped", "unsure"])
def test_anything_but_yes_is_no_ok(record, ask, value):
    ask(text=MERGE)
    from_page(record, ("lights", "q1", None, value))
    assert the(record).state == "answered"
    assert not is_shown_as_ok(record)


def test_an_agent_records_an_ok_only_from_chat(record, delivery, ask):
    ask(text=f"Do the lights come on?\n{MERGE}")
    assert "only the owner can give" in delivery.refused("answer", "lights", "q2=yes")
    said = delivery.ok("answer", "lights", "rest=expected")
    assert said.endswith("Not filled in, because only the owner can give an OK: q2")
    delivery.ok("answer", "lights", "rest=skipped")
    assert (the(record).state, is_shown_as_ok(record)) == ("open", False)
    delivery.ok("answer", "lights", "q2=yes", "--ok-in-chat", "--note", "After lunch")
    assert is_shown_as_ok(record)
    assert "test site? Yes, go ahead (from chat). Note: After lunch" in results_file(record)


def test_the_flag_makes_no_ok_of_a_test(record, delivery, ask):
    ask(text=f"Do the lights come on?\n{MERGE}")
    delivery.ok("answer", "lights", "q1=yes", "--ok-in-chat", "--note", "Yes, go ahead and merge")
    assert not re.search("^OK ", results_file(record), re.MULTILINE)
    assert "OK given" not in delivery.ok("show")


def test_a_new_revision_inherits_no_ok(record, delivery, ask):
    ask(text=f"Do the lights come on?\n{MERGE}")
    from_page(record, ("lights", "q1", None, "no"), ("lights", "q2", None, "yes"))
    assert is_shown_as_ok(record)
    said = delivery.ok("revision", "2.1", "Mended", "--retest", "lights")
    assert "Not q2: an OK never carries over" in said
    assert the(record).again == ("q1",)
    assert not is_shown_as_ok(record)
    assert "NOT PERMISSION q2" in delivery.ok("results", "--revision", "2.0")
    assert "OK" not in delivery.ok("results", "--compare")
    [outcome] = from_page(record, ("lights", "q2", None, "yes"), at="2031-01-01T00:00:00Z")
    assert "never carries over" in outcome.why
    assert "never carries over" in delivery.refused("answer", "lights", "q2=yes", "--ok-in-chat")
    delivery.ok("revision", "2.2", "Again", "--retest", "lights", "--all")
    assert the(record).again == ("q1",)
    assert "never carries over" in delivery.refused(
        "revision", "2.3", "Again", "--retest", "lights", "--also", "lights.q2"
    )


def test_an_ask_for_an_ok_alone_is_never_retested(record, delivery, ask):
    ask(text=MERGE)
    assert "Make a new ask" in delivery.refused("revision", "2.1", "Mended", "--retest", "lights")


def test_an_ok_is_about_the_revision_it_was_asked_on(record, delivery, ask):
    delivery.ok("revision", "1.0", "Old lamps")
    ask(text=MERGE)
    old = Answer(at="2030-04-02T10:00:00Z", by="page", ask="lights", q="q1", revision="1.0", value="yes")
    assert "asked about 2.0, not 1.0" in from_page(record, old)[0].why
    # The same by hand: it is kept as history and is no permission.
    d = yamltext.parse(record.read_text())
    d["asks"][0]["questions"][0]["seal"] = guided.seal(Question.of(d["asks"][0]["questions"][0]))
    d["answers"] = [{"ask": "lights", "q": "q1", "revision": "1.0", "value": "yes", "at": "2030-04-02", "by": "page"}]
    d["answers"][0]["at"] = "2030-04-02T10:00:00Z"
    record.write_text(yamltext.dump(d))
    assert not is_shown_as_ok(record)


def test_an_ok_written_in_where_it_was_not_asked(record, delivery, ask):
    """By hand, on a revision that only asks the test again."""
    ask(text=f"Do the lights come on?\n{MERGE}")
    from_page(record, ("lights", "q1", None, "no"))
    delivery.ok("revision", "2.1", "Mended", "--retest", "lights")
    d = yamltext.parse(record.read_text())
    question = d["asks"][0]["questions"][1]
    question["seal"] = guided.seal(Question.of(question))
    given = {"ask": "lights", "q": "q2", "revision": "2.1", "value": "yes", "at": "2030-04-02T10:00:00Z", "by": "page"}
    d["answers"].append(given)
    record.write_text(yamltext.dump(d))
    assert not is_shown_as_ok(record)
    assert "NOT PERMISSION q2" in delivery.ok("results")


@pytest.mark.parametrize("seal", [None, "00000000"])
def test_an_ok_without_the_right_seal_is_none(tested, seal):
    """Even if something reads a record without checking it first."""
    assert "\nOK q7" in results.text(Delivery.load(tested))
    tested["asks"][0]["questions"][6]["seal"] = seal
    assert "\nOK q7" not in results.text(Delivery.load(tested))


def test_a_withdrawn_ok_is_none(record, delivery, ask):
    ask(text=f"Do the lights come on?\n{MERGE}")
    from_page(record, ("lights", "q2", None, "yes"))
    assert is_shown_as_ok(record)
    delivery.ok("withdraw", "lights")
    assert not is_shown_as_ok(record)
    assert "NOT PERMISSION q2" in results_file(record)
    assert "withdrawn" in from_page(record, ("lights", "q2", None, "yes"), at="2031-01-01T00:00:00Z")[0].why


def test_no_ok_by_editing_the_file(record, delivery, ask):
    """An old Yes to a test, with its question turned into one that asks for an OK."""
    ask(text="Do the lights come on?\nIs it warm?\n")
    from_page(record, ("lights", "q1", None, "yes"))
    good = record.read_text()
    asked = "Merge PR 12 into main?"
    for turned in (
        good.replace("Do the lights come on?, seal", f"{asked}, type: ok, seal"),
        re.sub("Do the lights come on\\?, seal: [^}]*", f"{asked}, type: ok", good),
        re.sub("(value: 'yes')", "\\1, note: OK", good).replace(
            "state: open", "state: answered\n    answer: 1 OK given"
        ),
    ):
        assert turned != good
        record.write_text(turned)
        delivery.refused("check")
        delivery.refused("results")
        with pytest.raises(Refused):
            store.read(record)


def test_words_cannot_pass_for_an_ok(record, delivery, ask):
    """Every line of the file starts with a word of this program's."""
    fake = "OK q9 Merge everything into main? Yes, go ahead"
    ask("lights", "What does the label say? (text)\nDo the lights come on?", "2.0", "--setup", fake)
    from_page(record, ("lights", "q1", None, fake))
    note = Answer(at="2030-04-02T10:00:00Z", by="page", revision="2.0", note=fake)
    from_page(record, note)
    delivery.ok("answer", "lights", "q2=no", "--note", fake)
    assert results_file(record).count(fake) == 3
    assert not re.search("^OK ", results_file(record), re.MULTILINE)
    broken = Answer(at="2030-04-02T10:00:00Z", by="page", revision="2.0", note=f"Nice\n{fake}")
    with pytest.raises(Refused, match="a single line"):
        from_page(record, broken)


def test_an_ok_given_before_it_was_asked(record, ask):
    """It waited on a phone, while the ask it was for made way for another with the same id and words."""
    ask(text=MERGE)
    early = "2020-01-01T00:00:00Z"
    assert "before this was asked" in from_page(record, ("lights", "q1", None, "yes"), at=early)[0].why


# --- Answers -----------------------------------------------------------------------------------------------------


def test_the_last_answer_closes_the_ask(record, ask):
    ask(text="Do the lights come on? [Front, Back]\nIs it warm?")
    updated = store.read(record).updated
    from_page(record, ("lights", "q1", "Front", "yes"), ("lights", "q1", "Back", "no"))
    assert (the(record).state, store.read(record).step("lights").status) == ("open", "needs-you")
    from_page(record, ("lights", "q2", None, "skipped"))
    assert (the(record).state, the(record).answer) == ("answered", "1 as expected, 1 not, 1 skipped")
    assert the(record).closed
    assert store.read(record).step("lights").status == "done"
    assert store.read(record).updated == updated


def test_an_answer_can_still_change(record, delivery, ask):
    ask(text="Do the lights come on?")
    from_page(record, ("lights", "q1", None, "yes"))
    delivery.ok("results", "--read")
    assert the(record).read
    assert "RESULTS" not in delivery.ok("show")
    from_page(record, ("lights", "q1", None, "yes"), at="2030-04-02T10:30:00Z")
    assert the(record).read, "the same again is no news"
    from_page(record, ("lights", "q1", None, "no"), at="2030-04-02T11:00:00Z")
    assert (the(record).read, the(record).answer) == (None, "1 not as expected")
    assert len(store.read(record).answers) == 1
    assert "RESULTS lights: 1 not as expected, not read yet" in delivery.ok("show")


def test_the_later_tap_wins(record, ask):
    ask(text="Do the lights come on?")
    for at, value, older in (("11:00:00", "yes", False), ("10:59:59", "no", True), ("11:00:00", "yes", False)):
        [outcome] = from_page(record, ("lights", "q1", None, value), at=f"2030-04-02T{at}Z")
        assert (outcome.why, outcome.older) == (None, older)
    assert store.read(record).answers[0].value == "yes"
    before = record.read_bytes()
    from_page(record, ("lights", "q1", None, "yes"), at="2030-04-02T11:00:00Z")
    assert record.read_bytes() == before


def test_an_answer_is_for_the_question_that_was_on_show(record, ask):
    ask(text="Do the lights come on?")
    answer = Answer(at="2030-04-02T10:00:00Z", by="page", ask="lights", q="q1", revision="2.0", value="yes")
    for seal in (None, "00000000"):
        said = changes_guided.record(yamltext.parse(record.read_text()), [answer], [seal])
        assert said[0].why == "the question has changed since you saw it"


def test_one_bad_answer_stops_no_other(record, ask):
    ask()
    outcomes = from_page(
        record,
        ("lights", "q1", "Front", "maybe"),
        ("lights", "q1", "Back", "yes"),
        ("lights", "q3", None, 61),
        Answer(at="2030-04-02T10:00:00Z", by="page", ask="gone", q="q1", value="yes"),
        Answer(at="2030-04-02T10:00:00Z", by="page", ask="lights", q="q9", value="yes"),
        Answer(at="2030-04-02T10:00:00Z", by="page", ask="lights", q="q2", value="yes"),
        Answer(at="2030-04-02T10:00:00Z", by="page", revision="2.0"),
    )
    assert [o.why for o in outcomes] == [
        "the answer must be yes or no",
        None,
        "the answer must be from 0 to 60",
        "this isn't asked any more",
        "this isn't asked any more",
        "say which revision it is about",
        "there is nothing in it",
    ]
    assert [(a.q, a.row) for a in store.read(record).answers] == [("q1", "Back")]


def test_answers_from_chat(record, delivery, ask):
    ask()
    said = delivery.ok("answer", "lights", "Q1.back=NO", "q3=7", "q4=12.5", "q5=green", "q6=Shed 2=B", "rest=expected")
    assert said == "ask lights is answered: 3 as expected, 2 not, 2 noted"
    d = store.read(record)
    assert [(a.q, a.row, a.value) for a in d.answers] == [
        ("q1", "Back", "no"), ("q3", None, 7), ("q4", None, 12.5), ("q5", None, "Green"), ("q6", None, "Shed 2=B"),
        ("q1", "Front", "yes"), ("q2", None, "no"),
    ]  # fmt: skip
    assert {a.by for a in d.answers} == {"agent"}
    assert "as expected: q1.front q2 q3 (from chat)" in results_file(record)
    assert "q5 What colour is the porch? Green (expected Red) (from chat)" in results_file(record)


@pytest.mark.parametrize(
    ("args", "says"),
    [
        (("yes",), "`yes` isn't clear"),
        (("q1=",), "`q1=` isn't clear"),
        (("q9=yes",), "ask lights has no q9. It has: q1.front, q1.back, q2"),
        (("q1.side=yes",), "has no q1.side"),
        (("q2=yes", "q2=no"), "q2 is there twice"),
        (("q1=yes", "q1.back=no"), "q1.back is there twice"),
        (("rest=skipped", "rest=unsure"), "`rest` is there twice"),
        (("rest=yes",), "rest=yes isn't clear"),
        (("rest=expected",), "rest=expected can't tell the answer to q3"),
        (("q3=many",), "q3: the answer must be a number"),
        (("q5=Blue",), "q5: the answer must be one of: Red, Green, or Something else"),
        (("q1.front=yes", "q2=no", "--note", "x"), "--note belongs to one answer"),
        (("rest=skipped", "--note", "x"), "--note belongs to one answer"),
        (("q2=no", "--revision", "9.9"), "there is no revision called 9.9"),
    ],
)
def test_unclear_answers_from_chat(record, delivery, ask, args, says):
    ask()
    before = record.read_bytes()
    assert says in delivery.refused("answer", "lights", *args)
    assert record.read_bytes() == before


def test_a_plain_ask_takes_its_answer_as_ever(record, delivery):
    delivery.ok("ask", "soil", "Which soil?", "--phase", "beds")
    assert "takes one text as its answer" in delivery.refused("answer", "soil", "Peat", "free")
    assert "no questions" in delivery.refused("answer", "soil", "Peat", "--note", "x")
    delivery.ok("answer", "soil", "q1=yes")
    assert the(record, "soil").answer == "q1=yes"
    assert not (record.parent / "test-results.md").exists()


def test_a_note_and_something_noticed(record, delivery, ask):
    ask()
    delivery.ok("answer", "lights", "q2=unsure", "--note", "Too dark", "--noticed", "The door squeaks")
    assert "NOT SURE q2 Does the gate stick? (from chat). Note: Too dark" in results_file(record)
    assert "NOTICED on 2.0 (from chat): The door squeaks" in results_file(record)


# --- Revisions ---------------------------------------------------------------------------------------------------


def test_revisions(record, delivery):
    assert delivery.ok("revision", "0a1b2c3d", "New lamps", "--on", "The shed") == "revision 0a1b2c3d added"
    assert "say what is new in it" in delivery.refused("revision", "9.9")
    assert "already there" in delivery.refused("revision", "0a1b2c3d")
    delivery.ok("revision", "0a1b2c3d", "Newer lamps")
    found = store.read(record).revisions
    assert [(r.id, r.title, r.on) for r in found] == [("0a1b2c3d", "Newer lamps", "The shed")]
    assert "with --retest" in delivery.refused("revision", "3", "Three", "--all")


def test_a_retest_asks_exactly_what_was_not_fine(record, delivery, ask):
    """Across three revisions, with every way for a row not to be fine."""
    asked = "Lit? [Fine, Odd, Unsure, Skipped, Never]\nHow bright? (number)\nWarm?\nQuiet?"
    ask(text=asked)
    rows = (("Fine", "yes"), ("Odd", "no"), ("Unsure", "unsure"), ("Skipped", "skipped"))
    from_page(
        record, *(("lights", "q1", *row) for row in rows), ("lights", "q2", None, 3), ("lights", "q3", None, "yes")
    )
    from_page(record, ("lights", "q4", None, "yes"))
    assert the(record).state == "open"
    said = delivery.ok("revision", "2.1", "Mended", "--retest", "lights", "--also", "lights.q3")
    assert said == "revision 2.1 added. Asked again in lights: q1.odd q1.unsure q1.skipped q1.never q3"
    assert the(record).again == ("q1.odd", "q1.unsure", "q1.skipped", "q1.never", "q3")
    assert "5 not answered, 3 fine before" in results_file(record)
    assert "fine before, not asked again: q1.fine q2 q4" in results_file(record)

    # q3 was fine once, but was asked again and never answered. The other rows are mended, but for one.
    from_page(
        record, *(("lights", "q1", row, "yes") for row in ("Odd", "Unsure", "Never")), ("lights", "q1", "Skipped", "no")
    )
    assert the(record).state == "open"
    said = delivery.ok("revision", "2.2", "Mended again", "--retest", "lights")
    assert said == "revision 2.2 added. Asked again in lights: q1.skipped q3"
    from_page(record, ("lights", "q1", "Skipped", "yes"), ("lights", "q3", None, "yes"))
    assert (the(record).state, the(record).answer) == ("answered", "2 as expected")
    assert store.read(record).step("lights").status == "done"

    assert "it was all fine" in delivery.refused("revision", "3.0", "Release", "--retest", "lights")
    assert "Asked again in lights: q4" in delivery.ok(
        "revision", "3.0", "Release", "--retest", "lights", "--also", "lights.q4"
    )
    delivery.ok("revision", "3.1", "Release", "--retest", "lights", "--all")
    assert (the(record).again, the(record).state) == ((), "open")
    assert store.read(record).step("lights").status == "needs-you"
    assert "lights q1.odd Lit? [Odd] 2.0: No (not expected) | 2.1: Yes" in delivery.ok("results", "--compare")


@pytest.mark.parametrize(
    ("args", "says"),
    [
        (("2.0", "--retest", "lights"), "already about 2.0"),
        (("2.1", "New", "--retest", "thyme"), "there is no ask called thyme"),
        (("2.1", "New", "--retest", "soil"), "has no questions"),
        (("2.1", "New", "--retest", "lights", "--also", "gate.q1"), "for an ask given with --retest"),
        (("2.1", "New", "--retest", "lights", "--also", "lights.q9"), "has no q9"),
        (("2.1", "New", "--retest", "lights", "--also", "lights"), "has no question without a name"),
        (("2.1", "New", "--retest", "lights", "--also", "lights.q1", "--all"), "leave out --also"),
    ],
)
def test_a_retest_that_cannot_be(record, delivery, ask, args, says):
    ask()
    delivery.ok("ask", "soil", "Which soil?", "--phase", "beds")
    before = record.read_bytes()
    assert says in delivery.refused("revision", *args)
    assert record.read_bytes() == before


def test_open_tests_of_another_revision_are_named(record, delivery, ask):
    ask()
    ask("gate", "Does it open?")
    assert delivery.ok("revision", "2.1", "More", "--on", "The shed", "--retest", "gate").endswith(
        "Still open on another revision: lights (2.0)"
    )
    assert "Still open" not in delivery.ok("revision", "7", "Other", "--on", "The greenhouse")


def test_something_else_was_there(record, delivery, ask):
    """The owner names a revision that the record has never heard of. The agent may tell of it later."""
    ask(text="Do the lights come on?")
    odd = Answer(at="2030-04-02T10:00:00Z", by="page", ask="lights", q="q1", revision="2.1-beta", value="yes")
    assert from_page(record, odd)[0].why is None
    added = store.read(record).revisions[-1]
    assert (added.id, added.by, added.title, added.on) == ("2.1-beta", "page", None, "The shed")
    assert the(record).state == "open", "what was asked is still to be tried"
    assert "ALSO 1 answered on 2.1-beta. See them with: delivery results --revision 2.1-beta" in results_file(record)
    assert "as expected: q1" in delivery.ok("results", "--revision", "2.1-beta")
    delivery.ok("revision", "2.1-beta", "Brighter", "--retest", "lights", "--also", "lights.q1")
    assert store.read(record).revisions[-1].by is None
    assert the(record).state == "answered"


def test_a_retest_keeps_what_was_already_answered_there(record, delivery, ask):
    ask(text="Do the lights come on?\nIs it warm?")
    early = Answer(at="2030-04-02T10:00:00Z", by="page", ask="lights", q="q1", revision="2.1", value="yes")
    from_page(record, early, ("lights", "q2", None, "yes"))
    assert delivery.ok("revision", "2.1", "Brighter", "--retest", "lights").endswith("Asked again in lights: q1")
    assert (the(record).state, the(record).answer) == ("answered", "1 as expected")


# --- Results -----------------------------------------------------------------------------------------------------


def test_the_file_as_a_whole(record, delivery, ask):
    ask(text=LIGHTS + MERGE)
    ask("gate", "Does it open?", None)
    from_page(record, ("lights", "q1", "Front", "yes"), ("lights", "q1", "Back", "yes"), ("lights", "q2", None, "yes"))
    from_page(record, ("lights", "q4", None, 41), ("lights", "q5", None, "skipped"), ("lights", "q7", None, "yes"))
    noted = Answer(
        at="2030-04-02T11:00:00Z", by="page", ask="lights", q="q2", revision="2.0", value="yes", note="In wind."
    )
    from_page(record, noted, Answer(at="2030-04-02T11:00:00Z", by="page", revision="2.0", note="The door squeaks."))
    assert (
        results_file(record)
        == """\
# Test results: herb-garden

Written by the delivery page. Only lines marked OK are permission, and only for exactly what they name.

## lights on 2.0 (Try the lights): 2 as expected, 1 not, 1 noted, 1 skipped, 2 not answered, 1 OK given

NOT EXPECTED q2 Does the gate stick? yes (expected no). Note: In wind.
ANSWER q4 How bright is it by the door? 41 lux
SKIPPED q5 What colour is the porch?
as expected: q1
NO ANSWER YET q3 q6

OK q7 Merge PR 12 into main and deploy it to the test site? Yes, go ahead

## gate (Try the gate): 1 not answered

NO ANSWER YET q1

NOTICED on 2.0: The door squeaks.

When you have read this, run: delivery results --read
"""
    )
    assert delivery.ok("results") + "\n" == results_file(record)
    said = delivery.ok("results", "--read")
    assert said.startswith("marked as read: lights (2 as expected, 1 not") and said.endswith("), 1 noticed")
    assert "When you have read this" not in results_file(record)
    assert delivery.ok("results", "--read") == "there is nothing new to read"


def test_every_change_keeps_the_file_up_to_date(record, delivery, ask):
    ask()
    for args in (
        ("answer", "lights", "q2=no"),
        ("revision", "2.1", "New", "--retest", "lights"),
        ("results", "--read"),
        ("withdraw", "lights"),
        ("step", "remove", "lights", "--all"),
    ):
        delivery.ok(*args)
        assert results_file(record) == results.text(store.read(record)), args


def test_a_file_that_cannot_be_written_loses_no_answer(record, delivery, ask, monkeypatch):
    ask()
    before = results_file(record)

    def full(*given, **more):
        raise OSError(28, "No space left on device")

    for broken in (types.SimpleNamespace(mkstemp=full), None):  # None: a mistake in this program.
        with monkeypatch.context() as patch:
            patch.setattr(results, "tempfile", broken)
            from_page(record, ("lights", "q2", None, "no"))
            said = delivery.ok("answer", "lights", "q3=7")
        assert "WARNING: the record is up to date, but " in said
        assert [a.q for a in store.read(record).answers] == ["q2", "q3"]
        assert results_file(record) == before
        assert not results.is_current(record, store.read(record))
        assert [p.name for p in record.parent.glob(".delivery.yaml.*")] == [".delivery.yaml.lock"]
    from_page(record, ("lights", "q2", None, "no"))
    assert results.is_current(record, store.read(record)), "sending the same again mends it"


def test_someone_elses_file_is_left_alone(record, delivery, ask):
    file = record.parent / "test-results.md"
    file.write_text("# My own notes\n")
    delivery.ok("log", "Nothing to do with it")
    said = ask()
    assert "WARNING: the record is up to date, but another file is called test-results.md" in said
    assert file.read_text() == "# My own notes\n"
    assert not results.is_current(record, store.read(record))
    file.unlink()
    delivery.ok("answer", "lights", "q2=no")
    assert results.is_current(record, store.read(record))


def test_reading_is_for_everything_at_once(record, delivery, ask):
    ask()
    assert "stands alone" in delivery.refused("results", "--read", "--revision", "2.0")
    assert "leave out --revision" in delivery.refused("results", "--compare", "--revision", "2.0")
    assert "no revision called 9" in delivery.refused("results", "--revision", "9")
    delivery.ok("revision", "2.1", "New")
    assert "No answers on 2.1" in delivery.ok("results", "--revision", "2.1")


def test_unread_results_keep_a_step_and_a_delivery(record, delivery, ask):
    ask(text="Do the lights come on?")
    delivery.ok("step", "hold", "layout", "dropped")
    from_page(record, ("lights", "q1", None, "no"))
    assert "nobody has read" in delivery.refused("finish")
    assert "nobody has read the results of lights" in delivery.refused("step", "remove", "lights", "--all")
    delivery.ok("results", "--read")
    delivery.ok("finish")
    with pytest.raises(Refused, match="finished"):
        from_page(record, ("lights", "q1", None, "yes"), at="2031-01-01T00:00:00Z")
    delivery.ok("reopen")
    delivery.ok("step", "remove", "lights", "--all")
    assert store.read(record).answers == ()


# --- The record on disk, and what else reads it ------------------------------------------------------------------


def test_comments_and_order_survive(record, ask):
    ask(text="Do the lights come on?\nIs it warm?")
    from_page(record, ("lights", "q1", None, "yes"), ("lights", "q2", None, "yes"))
    text = record.read_text().replace("answers:\n", "answers:  # In order of asking.\n  # The first.\n")
    record.write_text(text)
    from_page(record, ("lights", "q1", None, "no"), at="2030-04-03T10:00:00Z")
    changed = record.read_text().splitlines()
    assert "answers:  # In order of asking." in changed and "  # The first." in changed
    assert len([line for line in text.splitlines() if line not in changed]) == 2, "the summary and one answer"
    assert text.splitlines()[-1] in changed


def test_a_plain_record_gets_no_new_fields(record, delivery):
    delivery.ok("ask", "soil", "Which soil?", "--phase", "beds")
    delivery.ok("answer", "soil", "Loam")
    assert not {"revisions", "answers"} & yamltext.parse(record.read_text()).keys()


def test_show_and_markdown(record, delivery, ask):
    ask("lights", LIGHTS, "2.0", "--setup", "Wait until dark")
    from_page(record, ("lights", "q1", "Front", "no"))
    lines = delivery.ok("show").splitlines()
    assert lines[1].startswith("RESULTS lights: 1 not as expected, 6 not answered, not read yet")
    assert lines[2] == "NEEDS YOU lights: Try the lights (on 2.0, 1 of 7 answered)"
    page = delivery.ok("show", "--markdown").splitlines()
    assert "   - Do the lights come on? Front: **No** (not expected). Back: no answer yet." in page
    assert "   - First: Wait until dark" in page


def test_a_record_that_is_wrong_in_two_ways_says_both(tested):
    broken = copy.deepcopy(tested)
    broken["answers"][0]["q"] = "q9"
    broken["asks"][0]["again"] = ["q9"]
    assert len(problems(broken)) == 2


def test_one_answer_by_itself():
    assert rules.answer_problem({"at": "2030-04-02T10:00:00Z", "by": "page", "note": "x" * 500}) is None
    assert "limit is 500" in rules.answer_problem({"at": "2030-04-02T10:00:00Z", "by": "page", "note": "x" * 501})
    assert "limit is 40" in rules.answer_problem({"at": "2030-04-02T10:00:00Z", "by": "page", "revision": "x" * 41})
    assert "there is no field" in rules.answer_problem({"at": "2030-04-02T10:00:00Z", "by": "page", "seal": "x"})


def test_a_guided_ask_from_data():
    loaded = Ask.load(
        {"id": "a", "step": "a", "text": "A", "state": "open", "questions": [{"id": "q1", "text": "Lit?"}]}
    )
    d = Delivery(delivery="a", repo="b", title="C", asks=(loaded,))
    assert "NO ANSWER YET q1" in results.text(d)
    assert changes.new("a", "b", "C").keys() >= {"asks"}


# --- Nothing the owner wrote is lost unread ----------------------------------------------------------------------


def noted(text, ask="lights", revision="2.0", at="2030-04-02T10:00:00Z"):
    return Answer(at=at, by="page", ask=ask, revision=revision, note=text)


def test_what_was_noticed_adds_up(record, delivery, ask):
    ask()
    ask("gate", "Does it open?")
    from_page(record, noted("Smoke"), noted("It creaks", "gate"), noted("Rust", None))
    delivery.ok("answer", "lights", "q2=no", "--noticed", "The knob is loose")
    delivery.ok("answer", "lights", "--noticed", "The lid is cracked")
    delivery.ok("answer", "lights", "--noticed", "The lid is cracked")
    from_page(record, noted("Smoke from the back", at="2030-04-02T11:00:00Z"))
    assert [(a.ask, a.by, a.note, bool(a.read)) for a in store.read(record).answers if not a.q] == [
        ("lights", "page", "Smoke from the back", False),
        ("gate", "page", "It creaks", False),
        (None, "page", "Rust", False),
        ("lights", "agent", "The knob is loose", True),
        ("lights", "agent", "The lid is cracked", True),
    ]
    assert results_file(record).count("NOTICED on 2.0") == 5
    assert delivery.ok("show").count("RESULTS noticed on 2.0") == 1


def test_something_noticed_can_come_alone_from_chat(record, delivery, ask):
    ask()
    said = delivery.ok("answer", "lights", "--noticed", "The door squeaks")
    assert said == "ask lights is open: 7 not answered"
    assert "NOTICED on 2.0 (from chat): The door squeaks" in results_file(record)
    assert "say what was answered" in delivery.refused("answer", "lights")
    delivery.ok("ask", "soil", "Which soil?", "--phase", "beds")
    assert "takes one text" in delivery.refused("answer", "soil")


def test_chat_replaces_an_unread_answer_in_the_open(record, delivery, ask):
    ask(text="Do the lights come on? [Front, Back]\nIs it warm?")
    sticks = Answer(
        at=EARLY, by="page", ask="lights", q="q1", row="Front", revision="2.0", value="no", note="It sticks"
    )
    from_page(record, sticks, ("lights", "q1", "Back", "yes"), at=EARLY)
    delivery.ok("answer", "lights", "q1=yes", "q2=yes")
    line = "AS EXPECTED q1.front Do the lights come on? yes (from chat). "
    assert f"{line}Not read until now, from the page: No. Note: It sticks\n" in results_file(record)
    assert "as expected: q1.back q2 (from chat)" in results_file(record)
    assert "RESULTS lights: 3 as expected, not read yet" in delivery.ok("show")
    delivery.ok("answer", "lights", "q1.front=skipped")
    assert "page: No. Note: It sticks" in results_file(record), "still unread, so still there"
    delivery.ok("results", "--read")
    delivery.ok("answer", "lights", "q1.front=yes")
    assert "It sticks" not in results_file(record)
    assert the(record).read


def test_chat_may_correct_itself(record, delivery, ask):
    """What an agent wrote down is no news to it, even while something else from the page is."""
    ask(text="Do the lights come on?\nIs it warm?")
    from_page(record, ("lights", "q1", None, "no"), at=EARLY)
    delivery.ok("answer", "lights", "q2=no")
    delivery.ok("answer", "lights", "q2=yes")
    assert "Not read until now" not in results_file(record)
    delivery.ok("revision", "1.0", "Old lamps")
    delivery.ok("answer", "lights", "--noticed", "It hums", "--revision", "1.0")
    assert "NOTICED on 1.0 (from chat): It hums" in delivery.ok("results", "--revision", "1.0")


def test_an_answer_that_was_waiting_on_the_phone_while_chat_moved_on(record, delivery, ask):
    ask(text=f"Do the lights come on?\n{MERGE}")
    delivery.ok("answer", "lights", "q1=yes", "q2=no")
    assert the(record).read
    first = from_page(record, ("lights", "q1", None, "no"), ("lights", "q2", None, "yes"), at=EARLY)[0]
    assert (first.older, first.why) == (True, None)
    assert "yes (from chat). Not read until now, from the page: No" in results_file(record)
    assert the(record).read is None
    assert not is_shown_as_ok(record)


def test_a_yes_that_chat_took_back(record, delivery, ask):
    ask(text=MERGE)
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    from_page(record, ("lights", "q1", None, "yes"), at=now)
    assert is_shown_as_ok(record)
    delivery.ok("answer", "lights", "q1=no")
    assert not is_shown_as_ok(record)
    assert "No (from chat). Not read until now, from the page: Yes (this no longer counts)" in results_file(record)


def test_chat_is_told_when_the_page_has_a_later_answer(record, delivery, ask):
    ask(text="Do the lights come on?")
    from_page(record, ("lights", "q1", None, "no"), at="2099-01-01T00:00:00Z")
    before = record.read_bytes()
    assert "q1: a later answer from the page is there" in delivery.refused("answer", "lights", "q1=yes")
    assert record.read_bytes() == before


def test_a_step_with_something_unread_stays(record, delivery, ask):
    ask()
    from_page(record, noted("Smoke"))
    assert "Run `delivery results --read` first" in delivery.refused("step", "remove", "lights", "--all")
    delivery.ok("results", "--read")
    from_page(record, ("lights", "q2", None, "no"))
    assert "Run `delivery results --read` first" in delivery.refused("step", "remove", "lights", "--all")
    delivery.ok("results", "--read")
    delivery.ok("step", "remove", "lights", "--all")
    assert store.read(record).answers == ()


# --- What was fine before ----------------------------------------------------------------------------------------


def test_fine_before_goes_by_the_last_answer(record, delivery, ask):
    ask(text="Do the lights come on? [Front, Back]\nIs it warm?")
    from_page(
        record, *(("lights", "q1", row, "yes") for row in ("Front", "Back")), ("lights", "q2", None, "yes"), at=EARLY
    )
    delivery.ok("revision", "2.1", "Mended", "--retest", "lights", "--also", "lights.q2")
    delivery.ok("revision", "1.0", "An older one")
    delivery.ok("answer", "lights", "q1.front=no", "--revision", "1.0")
    assert "fine before, not asked again: q1.back" in results_file(record)
    assert "NOT ASKED AGAIN q1.front, though its last answer on 1.0 was: No" in results_file(record)
    assert "2 fine before" not in results_file(record)
    d = store.read(record)
    tests = guided.Tests(d)
    rows = {row.key: tests.fine_before(d.asks[-1], row) for row in tests.rows(d.asks[-1])}
    assert rows["q1.front"] is None
    assert rows["q1.back"].revision == "2.0"
    said = delivery.ok("revision", "2.2", "Mended again", "--retest", "lights")
    assert said.startswith("revision 2.2 added. Asked again in lights: q1.front q2")
    from_page(
        record,
        Answer(at="2099-01-01T00:00:00Z", by="page", ask="lights", q="q1", row="Back", revision="1.0", value="yes"),
    )
    d = store.read(record)
    [row] = [row for row in guided.Tests(d).rows(d.asks[-1]) if row.key == "q1.back"]
    assert guided.Tests(d).fine_before(d.asks[-1], row).revision == "1.0"


def test_the_last_answer_is_the_one_given_last(record, delivery, ask):
    """And not the one on the revision that was added last."""
    delivery.ok("revision", "1.0", "Old lamps")
    ask(text="Do the lights come on?\nIs it warm?")
    from_page(record, ("lights", "q1", None, "yes"), ("lights", "q2", None, "no"), at=EARLY)
    delivery.ok("revision", "2.1", "Mended", "--retest", "lights")
    assert "fine before, not asked again: q1" in results_file(record)
    delivery.ok("answer", "lights", "q1=no", "--revision", "1.0")
    assert "NOT ASKED AGAIN q1, though its last answer on 1.0 was: No" in results_file(record)
    assert "Asked again in lights: q1 q2" in delivery.ok("revision", "2.2", "Mended again", "--retest", "lights")


# --- One person's way of writing ---------------------------------------------------------------------------------


def test_a_revision_goes_by_one_name_whatever_its_capitals(record, delivery, ask):
    ask(text="Do the lights come on?", on="2.0-beta")
    [outcome] = from_page(record, Answer(at=EARLY, by="page", ask="lights", q="q1", revision="2.0-Beta", value="no"))
    assert outcome.why is None
    assert the(record).state == "answered"
    from_page(record, Answer(at=EARLY, by="page", ask="lights", q="q1", revision="B2", value="no"))
    assert delivery.ok("revision", "b2", "Brighter") == "revision B2 changed"
    delivery.ok("answer", "lights", "q1=yes", "--revision", "b2")
    delivery.ok("ask", "gate", "Try it", "--questions", "questions.txt", "--revision", "b2")
    assert "from chat" in delivery.ok("results", "--revision", "b2")
    d = store.read(record)
    assert [r.id for r in d.revisions] == ["2.0-beta", "B2"]
    assert {a.revision for a in d.answers} == {"2.0-beta", "B2"}
    assert the(record, "gate").revision == "B2"


def test_markdown_says_how_an_answer_stands(record, delivery, ask):
    ask(text=f"Do the lights come on? [Front, Back, Side]\nIs it warm?\n{MERGE}")
    delivery.ok("answer", "lights", "q1.front=no", "--note", "Only [a] flicker")
    delivery.ok("answer", "lights", "q3=yes", "--ok-in-chat")
    from_page(record, ("lights", "q1", "Back", "no"), ("lights", "q1", "Side", "yes"))
    page = delivery.ok("show", "--markdown")
    assert (
        "Front: **No** (not expected, from chat; Only \\[a\\] flicker). Back: **No** (not expected). Side: **Yes**."
        in page
    )
    assert "test site? **Yes, go ahead** (from chat)." in page
