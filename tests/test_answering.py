"""Writing from the page: who may, what is refused, and what the testing screens are given."""

import base64
import json
import re
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import invented
import pytest

pytest.importorskip("fastapi", reason="needs `uv sync --extra page`")
import httpx
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient
from serving import put, running, settings

from delivery_pages import changes, changes_guided, results, store
from delivery_pages.page import access, records, server, writing
from delivery_pages.settings import Settings
from delivery_pages.store import Refused

TESTED = "/allotment/guided-tests"
ANSWERS = f"{TESTED}/answers"
HERE = {"Origin": "http://localhost"}
AWAY = {"Host": "pages.example", "Origin": "https://pages.example"}
TEAM, AUDIENCE, EMAIL = "example-team", "example-audience", "Gardener@garden.example"
KEY, OTHER_KEY = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))
AT = "2030-04-03T10:00:00Z"
MOMENT = "2026-01-02T10:00:00Z"  # In the past, wherever this runs.


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(records, "LOOK_AGAIN_SECONDS", 3600)  # So a write must say that there is something new.


@pytest.fixture
def record(tmp_path):
    """Its times are in the past, because the server takes no answer from the future."""
    path = put(tmp_path, invented.tested())
    path.write_text(path.read_text().replace("2030-04", "2025-04"))
    return path


def client(tmp_path, **more):
    app = server.create(settings(tmp_path, **more), tmp_path)
    return TestClient(app, base_url="http://localhost", follow_redirects=False)


@pytest.fixture
def local(tmp_path, record):
    return client(tmp_path, answering="this-machine")


def data(client, **headers):
    return client.get(f"{TESTED}/data.json", headers=headers).json()


def questions(client, **headers):
    return {q["id"]: q for q in data(client, **headers)["asks"][0]["guided"]["questions"]}


def one(client, q="q2", **more):
    """An answer as the page sends it, with the seal of the question that it was given."""
    [ask] = data(client)["asks"]
    seal = next(x["seal"] for x in ask["guided"]["questions"] if x["id"] == q)
    return {"ask": "lights", "q": q, "revision": "2.1", "at": MOMENT, "seal": seal, "value": "no"} | more


def send(client, *answers, headers=HERE):
    content = json.dumps({"answers": list(answers)})  # Plain ASCII, so that it can hold half a character.
    json_type = [("Content-Type", "application/json")]
    return client.post(ANSWERS, content=content, headers=[*httpx.Headers(headers).multi_items(), *json_type])


# --- Tokens ------------------------------------------------------------------------------------------------------


def b64(content):
    return base64.urlsafe_b64encode(content).rstrip(b"=").decode()


def keys():
    public = KEY.public_key().public_numbers()
    n, e = (b64(x.to_bytes((x.bit_length() + 7) // 8, "big")) for x in (public.n, public.e))
    return {"keys": [{"kty": "EC", "kid": "k0"}, {"kty": "RSA", "kid": "k1", "n": n, "e": e}]}


def token(key=KEY, head=None, **claims):
    given = {"iss": f"https://{TEAM}.cloudflareaccess.com", "aud": [AUDIENCE], "email": EMAIL.lower()}
    given |= {"exp": time.time() + 600} | claims
    parts = [{"alg": "RS256", "kid": "k1"} | (head or {}), {k: v for k, v in given.items() if v is not None}]
    signed = ".".join(b64(json.dumps(part).encode()) for part in parts)
    return f"{signed}.{b64(key.sign(signed.encode(), padding.PKCS1v15(), hashes.SHA256()))}"


@pytest.fixture
def fetched(monkeypatch):
    """What Cloudflare answers when it is asked for its keys."""
    held = {"answer": keys, "asked": []}

    def fetcher(url):
        held["asked"].append(url)
        return lambda: held["answer"]()

    monkeypatch.setattr(access, "fetcher", fetcher)
    return held


ACCESS = {"answering": "cloudflare-access", "access_team": TEAM, "access_audience": AUDIENCE, "access_email": EMAIL}


@pytest.fixture
def away(tmp_path, record, fetched):
    return client(tmp_path, allowed_hosts=("pages.example",), **ACCESS)


def signed(given=None):
    return AWAY | {"Cf-Access-Jwt-Assertion": given or token()}


def test_the_one_who_signed_in_may_answer(away, record, fetched):
    assert send(away, one(away), headers=signed()).json()["answers"] == [{"state": "saved"}]
    assert send(away, one(away), headers=signed(token(email=EMAIL.upper(), aud=AUDIENCE))).status_code == 200
    assert store.read(record).answers[3].value == "no"
    assert fetched["asked"] == [f"https://{TEAM}.cloudflareaccess.com/cdn-cgi/access/certs"]


def spoilt(place, given=None):
    parts = token().split(".")
    parts[place] = given if given is not None else parts[place][:-6] + "AAAAAA"
    return ".".join(parts)


FORGED = b64(json.dumps({"iss": f"https://{TEAM}.cloudflareaccess.com", "aud": [AUDIENCE], "email": EMAIL}).encode())
BAD_TOKENS = {
    "none": lambda: None,
    "empty": lambda: " ",
    "junk": lambda: "junk",
    "two parts": lambda: "a.b",
    "not base64": lambda: "!.!.!",
    "expired": lambda: token(exp=time.time() - 60),
    "never ends": lambda: token(exp=None),
    "ends at a word": lambda: token(exp="later"),
    "ends at no number": lambda: token(exp=float("nan")),
    "not yet": lambda: token(nbf=time.time() + 600),
    "another key": lambda: token(OTHER_KEY),
    "spoilt signature": lambda: spoilt(2),
    "no signature": lambda: spoilt(2, ""),
    "other claims": lambda: spoilt(1, FORGED),
    "unsigned": lambda: spoilt(0, b64(b'{"alg":"none","kid":"k1"}')),
    "a weaker sign": lambda: token(head={"alg": "HS256"}),
    "an unknown key": lambda: token(head={"kid": "k9"}),
    "no key": lambda: token(head={"kid": None}),
    "another application": lambda: token(aud=["other"]),
    "no application": lambda: token(aud=None),
    "another team": lambda: token(iss="https://other.cloudflareaccess.com"),
}


@pytest.mark.parametrize("made", BAD_TOKENS.values(), ids=BAD_TOKENS)
def test_a_token_that_proves_nothing(away, record, made):
    before = record.read_bytes()
    given = made()
    answer = send(away, one(away), headers=signed(given) if given else AWAY)
    assert (answer.status_code, answer.json()["code"]) == (401, "sign-in")
    assert record.read_bytes() == before
    assert data(away, **(signed(given) if given else {}))["answering"] == {
        "may": False,
        "why_not": "sign-in",
        "file": None,
        "store": False,
    }


@pytest.mark.parametrize("email", ["someone@garden.example", None, 5, "", [EMAIL.lower()]])
def test_someone_else_who_signed_in(away, record, email):
    before = record.read_bytes()
    answer = send(away, one(away), headers=signed(token(email=email)))
    assert (answer.status_code, answer.json()["code"]) == (403, "not-you")
    assert record.read_bytes() == before


def test_two_tokens(away):
    headers = [*AWAY.items(), ("Cf-Access-Jwt-Assertion", token()), ("Cf-Access-Jwt-Assertion", token())]
    assert send(away, headers=headers).status_code == 401


def test_a_token_is_needed_on_the_machine_itself_too(away):
    assert send(away, one(away)).status_code == 401


@pytest.mark.parametrize(
    "answer", [OSError("down"), ValueError("not JSON"), {"keys": []}, [], {"keys": [{"kty": "RSA"}]}]
)
def test_without_cloudflares_keys_nothing_is_taken(away, record, fetched, answer):
    def fetch():
        if isinstance(answer, Exception):
            raise answer
        return answer

    fetched["answer"] = fetch
    before = record.read_bytes()
    said = send(away, one(away), headers=signed())
    assert (said.status_code, said.json()["code"]) == (503, "try-again")
    assert record.read_bytes() == before
    assert data(away, **signed())["answering"]["why_not"] == "try-again"


def test_keys_are_remembered_and_fetched_again_for_a_new_one(monkeypatch):
    fetches, clock = [], [1000.0]
    monkeypatch.setattr(access.time, "monotonic", lambda: clock[0])

    def fetch():
        fetches.append(clock[0])
        if len(fetches) == 3:
            raise OSError
        return keys()

    checker = access.Access(TEAM, AUDIENCE, EMAIL, fetch)
    checker.check([token()])
    clock[0] += 3600
    checker.check([token()])
    assert len(fetches) == 1
    for _ in range(3):
        with pytest.raises(access.Denied):
            checker.check([token(head={"kid": "k9"})])
    assert len(fetches) == 2, "junk makes it ask once a minute at most"
    clock[0] += 61
    with pytest.raises(access.Denied):
        checker.check([token(head={"kid": "k9"})])
    checker.check([token()])  # The old keys hold while Cloudflare can't be reached.
    assert len(fetches) == 3


# --- Settings ----------------------------------------------------------------------------------------------------


def test_off_is_the_default_and_refuses_every_write(tmp_path, record):
    page = client(tmp_path)
    before = record.read_bytes()
    for headers in (HERE, {}, signed()):
        answer = send(page, one(page), headers=headers | {"Host": "localhost"})
        assert (answer.status_code, answer.json()["code"]) == (403, "off")
    assert record.read_bytes() == before
    assert data(page)["answering"] == {"may": False, "why_not": "off", "file": None, "store": False}
    assert str(tmp_path) not in page.get(f"{TESTED}/data.json").text


@pytest.mark.parametrize(
    ("given", "says"),
    [
        ({"answering": "everyone"}, "Use one of: off, this-machine, cloudflare-access"),
        ({"answering": "cloudflare-access"}, "set access-team and access-audience and access-email too"),
        (ACCESS | {"access_email": ""}, "set access-email too"),
        (ACCESS | {"access_team": "https://example-team.cloudflareaccess.com"}, "the name before"),
        (ACCESS | {"answering": "off"}, "do nothing unless"),
        ({"answering": "this-machine", "host": "0.0.0.0"}, "can be opened from elsewhere"),
        ({"answering": "this-machine", "host": "pages.example"}, "can be opened from elsewhere"),
        ({"answering": "this-machine", "allowed_hosts": ("pages.example",)}, "can be opened from elsewhere"),
    ],
)
def test_settings_that_make_no_sense_stop_the_server(tmp_path, given, says):
    with pytest.raises(Refused, match=re.escape(says)):
        server.create(settings(tmp_path, **given), tmp_path)


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "::1"])
def test_this_machine_by_any_name(tmp_path, host):
    server.create(settings(tmp_path, answering="this-machine", host=host), tmp_path)


def test_answering_can_be_set_like_the_rest(tmp_path):
    file = tmp_path / "config.toml"
    file.write_text('answering = "cloudflare-access"\naccess-team = "example-team"\n')
    found = Settings.load({"DELIVERY_CONFIG": str(file), "DELIVERY_ACCESS_EMAIL": EMAIL})
    assert (found.answering, found.access_team, found.access_email) == ("cloudflare-access", "example-team", EMAIL)
    file.write_text('access-team = ""\n')
    with pytest.raises(Refused, match="`access-team` must be text"):
        Settings.load({"DELIVERY_CONFIG": str(file)})


# --- What is refused before anything is read ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "origin",
    [
        None,
        "null",
        "",
        "http://evil.example",
        "http://localhost.evil.example",
        "http://localhost:9999",
        "https://localhost:80",
        "file://localhost",
        "http://user@localhost",
        "http://localhost/",
        "http://[",
    ],
)
def test_other_websites_cannot_answer(local, record, origin):
    before = record.read_bytes()
    answer = send(local, one(local), headers={"Origin": origin} if origin is not None else {})
    assert (answer.status_code, answer.json()["code"]) == (403, "elsewhere")
    assert record.read_bytes() == before


def test_where_the_page_itself_is(local, away):
    for host, origin in (("localhost:8642", "http://localhost:8642"), ("[::1]:8642", "http://[::1]:8642")):
        assert send(local, headers={"Host": host, "Origin": origin}).status_code == 200
    port = signed() | {"Host": "PAGES.example:443"}
    assert send(away, headers=port).status_code == 200
    assert send(away, headers=signed() | {"Origin": "http://pages.example"}).status_code == 403, "not over plain http"
    assert send(local, headers=[("Origin", "http://localhost"), ("Origin", "http://localhost")]).status_code == 403
    assert send(local, headers=HERE | {"Host": "evil.example"}).status_code == 421


@pytest.mark.parametrize("name", writing.PASSED_ON)
def test_a_proxy_is_not_this_machine(local, name):
    assert send(local, one(local), headers=HERE | {name: "203.0.113.7"}).json()["code"] == "not-you"
    assert data(local, **{name: "203.0.113.7"})["answering"]["file"] is None


@pytest.mark.parametrize(
    ("content", "kind", "status"),
    [
        (b'{"answers": []}', "text/plain", 415),
        (b'{"answers": []}', "application/x-www-form-urlencoded", 415),
        (b'{"answers": []}', None, 415),
        (b"{" + b" " * 64_000, "application/json", 413),
        (b"answers", "application/json", 400),
        (b"\xff\xfe", "application/json", 400),
        (b"[]", "application/json", 400),
        (b'{"answers": {}}', "application/json", 400),
        (b'{"answers": [], "steps": []}', "application/json", 400),
        (b'{"answers": [NaN]}', "application/json", 400),
        (b'{"answers": ' + b"[" * 30_000, "application/json", 400),
        (b'{"answers": [' + b"9" * 9_000 + b"]}", "application/json", 400),
        (b'{"answers": []}', "application/json; charset=utf-8", 200),
    ],
)
def test_what_is_sent_is_json_and_small(local, record, content, kind, status):
    before = record.read_bytes()
    headers = HERE | ({"Content-Type": kind} if kind else {})
    answer = local.post(ANSWERS, content=content, headers=headers)
    assert answer.status_code == status, answer.text
    assert status == 200 or answer.json().keys() == {"code", "why"}
    assert record.read_bytes() == before


def test_the_checks_come_in_order(away, monkeypatch):
    """So that nobody's token is looked at for a request that would be refused anyway."""
    looked = []
    monkeypatch.setattr(access.Access, "check", lambda self, tokens: looked.append(tokens))
    away.post(ANSWERS, content=b"x", headers=signed() | {"Host": "evil.example"})
    away.post(ANSWERS, content=b"x", headers=signed() | {"Origin": "https://evil.example"})
    away.post(ANSWERS, content=b"x", headers=signed())
    away.post(ANSWERS, content=b"x" * 70_000, headers=signed() | {"Content-Type": "application/json"})
    assert looked == []
    send(away, headers=signed())
    assert len(looked) == 1


def test_only_answers_have_an_address_that_writes(local):
    paths = {(m, r.path) for r in local.app.routes for m in r.methods if m not in ("GET", "HEAD")}
    assert paths == {("POST", "/{repo}/{slug}/looked"), ("POST", "/{repo}/{slug}/answers")}


# --- Answers -----------------------------------------------------------------------------------------------------


def test_answers_are_saved_and_seen_at_once(local, record):
    updated = store.read(record).updated
    said = send(
        local, one(local), one(local, "q4", value="Green", note=" A dark\n green "), one(local, "q3", value=8.0)
    )
    assert said.json() == {"answers": [{"state": "saved"}] * 3, "file_current": True}
    asked = questions(local)
    assert [asked[q]["rows"][0]["answer"]["said"] for q in ("q2", "q4", "q3")] == ["No", "Green", "8"]
    assert asked["q4"]["rows"][0]["answer"]["note"] == "A dark green"
    assert (record.parent / "test-results.md").read_text() == results.text(store.read(record))
    assert store.read(record).updated == updated, "or it would hide that the agents have gone quiet"
    before, file = record.read_bytes(), (record.parent / "test-results.md").read_text()
    assert send(local, one(local, "q3", value=8)).json()["answers"] == [{"state": "saved"}]
    assert record.read_bytes() == before
    earlier = one(local, "q3", value=9, at="2026-01-01T10:00:00Z")
    assert send(local, earlier).json()["answers"] == [{"state": "older"}]
    before = record.read_bytes()
    assert send(local, earlier).json()["answers"] == [{"state": "older"}]
    assert record.read_bytes() == before
    assert (record.parent / "test-results.md").read_text() == file


def test_each_answer_is_judged_alone(local, record):
    def refused(**more):
        return one(local, "q5", **more)

    bad = [
        "yes",
        refused(value="x" * 201),
        refused(value="Shed\u0000"),
        refused(value="\ud800"),
        refused(value=["Shed"]),
        refused(value=True),
        refused(value="Shed", note="x" * 501),
        refused(value="Shed", at="yesterday"),
        refused(value="Shed", at="2026-01-02T10:00:00"),
        refused(value="Shed", at=5),
        refused(value="Shed", at="0001-01-01T00:00:00+01:00"),
        refused(value="Shed", by="agent"),
        refused(value="Shed", read=MOMENT),
        refused(value="Shed", seal="00000000"),
        refused(value="Shed", seal=None),
        refused(value="Shed", ask="gone"),
        refused(value="Shed", ask=["lights"]),
        refused(value="Shed", revision=None),
        refused(value="Shed", revision="--retest"),
        refused(value="Shed", missed="skipped"),
        refused(value=None),
    ]
    said = send(local, *bad, refused(value="Shed")).json()["answers"]
    assert [a["state"] for a in said] == ["refused"] * len(bad) + ["saved"], said
    assert all(a["why"] for a in said[:-1])
    [kept] = [a for a in store.read(record).answers if a.q == "q5"]
    assert (kept.value, kept.by) == ("Shed", "page")


def test_an_answer_from_the_future_counts_as_given_now(local, record):
    send(local, one(local, value="no", at="2999-01-01T00:00:00Z"))
    assert store.read(record).answers[3].at < "2100"


def test_the_last_answer_closes_the_ask_and_an_ok_shows(local, record):
    send(
        local, one(local, "q1", row="By the greenhouse", value="yes"), one(local, "q4", value="Red"),
        one(local, "q5", missed="skipped", value=None), one(local, "q6", value="yes"),
    )  # fmt: skip
    [ask] = data(local)["asks"]
    assert (ask["state"], ask["answer"]) == ("answered", "4 as expected, 1 not, 1 not sure, 1 skipped, 1 OK given")
    assert data(local)["steps"][0]["status"] == "done"
    standing = {q: rows["rows"][0]["answer"]["standing"] for q, rows in questions(local).items()}
    assert [q for q, s in standing.items() if s == "ok"] == ["q6"]
    assert re.findall("^OK .*", (record.parent / "test-results.md").read_text(), re.MULTILINE) == [
        "OK q6 Merge PR 12 into main and deploy it to the test site? Yes, go ahead"
    ]


def test_a_test_with_a_yes_is_never_an_ok_on_the_page(local):
    send(local, one(local, "q2", value="yes", note="OK"), one(local, "q5", value="Yes, go ahead"))
    found = [r["answer"]["standing"] for q in questions(local).values() for r in q["rows"] if r["answer"]]
    assert "ok" not in found


def test_something_else_was_there(local, record):
    send(local, one(local, revision="2.2 beta"), {"revision": "2.2 beta", "note": "It hums", "at": MOMENT})
    shown = data(local)
    assert shown["revisions"][-1]["id"] == "2.2 beta"
    assert (shown["revisions"][-1]["by"], shown["revisions"][-1]["on"]) == ("page", "The shed")
    assert questions(local)["q2"]["rows"][0]["others"][0]["revision"] == "2.2 beta"
    assert [n["note"] for n in shown["noticed"] if n["revision"] == "2.2 beta"] == ["It hums"]


def test_a_finished_delivery_offers_no_answering(local, record):
    finished(record)
    local.app.state.records.look_again()
    assert data(local)["answering"] == {"may": False, "why_not": "finished", "file": None, "store": False}


def broken(record):
    record.write_text("phases: [")


def finished(record):
    d = store.yamltext.parse(record.read_text())
    d |= {"finished": "2030-05-01T10:00Z", "asks": [], "answers": [], "steps": []}
    record.write_text(store.yamltext.dump(d))


def full(record):
    text = record.read_text()
    record.write_text(f"{text}# {'x' * (records.LARGEST - len(text.encode()) - 3)}\n")


def renamed(record):
    record.write_text(record.read_text().replace("guided-tests", "other-tests"))


@pytest.mark.parametrize(
    ("change", "status", "code"),
    [(broken, 409, "broken"), (finished, 409, "finished"), (full, 409, "full"), (renamed, 409, "gone")],
)
def test_a_delivery_that_takes_no_answers(local, record, change, status, code):
    answer = one(local)
    change(record)
    before = record.read_bytes()
    said = send(local, answer)
    assert (said.status_code, said.json()["code"]) == (status, code)
    assert record.read_bytes() == before


def test_an_address_with_no_delivery(local, record):
    said = local.post("/allotment/nowhere/answers", json={"answers": []}, headers=HERE)
    assert (said.status_code, said.json()["code"]) == (404, "gone")


def test_a_lock_that_is_held_means_try_again(local, record, monkeypatch):
    monkeypatch.setattr(store, "LOCK_WAIT_SECONDS", 0.05)
    answer = one(local)
    said = []
    store.update(record, lambda d: said.append(send(local, answer)) or "")
    assert (said[0].status_code, said[0].json()["code"]) == (503, "try-again")


def test_a_results_file_that_cannot_be_written(local, record):
    (record.parent / "test-results.md").write_text("Mine\n")
    said = send(local, one(local)).json()
    assert said == {"answers": [{"state": "saved"}], "file_current": False}
    assert store.read(record).answers[3].value == "no"
    assert data(local)["answering"]["file"]["current"] is False
    (record.parent / "test-results.md").unlink()
    assert send(local).json() == {"answers": [], "file_current": True}


def test_a_kept_copy_takes_no_answers(tmp_path, record):
    finished(record)
    record.write_text(
        record.read_text().replace("asks: []", "asks:").replace("answers: []\n", "").replace("asks:\n", "")
    )
    page = client(tmp_path, answering="this-machine")
    page.app.state.archive.keep_all(page.app.state.records.latest())
    record.unlink()
    page.app.state.records.look_again()
    assert send(page).json()["code"] == "archived"


# --- What the testing screens are given --------------------------------------------------------------------------


def test_the_data_of_a_guided_ask(local, record):
    [ask] = data(local)["asks"]
    told = ask["guided"]
    assert "answers" not in data(local), "each is with its question"
    assert not {"questions", "setup", "revision", "again", "read"} & ask.keys()
    assert (told["setup"], told["revision"], told["asked"], told["answered"]) == ("Wait until dark.", "2.1", 8, 4)
    assert (told["read"], told["unread"], len(told["questions"])) == (None, True, 6)
    first = told["questions"][0]
    assert (first["kind"], first["expect"], [r["key"] for r in first["rows"]]) == (
        "yes-no",
        "yes",
        ["q1.front", "q1.back", "q1.by-the-greenhouse"],
    )
    front = first["rows"][0]
    assert front["answer"] == {
        "revision": "2.1", "value": "yes", "missed": None, "said": "Yes", "standing": "expected", "note": None,
        "at": "2025-04-02T20:00:00Z", "from_chat": False, "replaced": [],
    }  # fmt: skip
    assert [(a["revision"], a["standing"], a["note"]) for a in front["others"]] == [
        ("2.0", "not-expected", "Only a flicker")
    ]
    assert first["rows"][2]["answer"] is None
    assert [q["kind"] for q in told["questions"]] == ["yes-no", "yes-no", "number", "pick", "text", "ok"]
    file = {"path": str(record.parent / "test-results.md"), "current": False}
    assert data(local)["answering"] == {"may": True, "why_not": None, "file": file, "store": True}
    send(local)
    assert data(local)["answering"]["file"]["current"] is True


def test_the_path_is_only_for_who_may_answer(away, record):
    assert data(away, **signed())["answering"]["file"]["path"] == str(record.parent / "test-results.md")
    for headers in ({}, signed(token(email="someone@garden.example"))):
        assert str(record.parent) not in away.get(f"{TESTED}/data.json", headers=headers).text


def test_the_documented_data_is_what_is_sent(local):
    """Every field of a guided ask in docs/answering.md, and no other."""
    text = (Path(__file__).parents[1] / "docs/answering.md").read_text()
    shown, sent = (json.loads(block) for block in re.findall(r"```json\n(.*?)```", text, re.DOTALL)[:2])
    real = data(local)

    def fields(given):
        ask = given["asks"][0]["guided"]
        row = ask["questions"][0]["rows"][0]
        parts = (ask, ask["questions"][0], row, row["answer"], given["noticed"][0], given["answering"])
        return [set(part) for part in (*parts, given["answering"]["file"], given["revisions"][0])]

    assert fields(shown) == fields(real)
    assert set().union(*sent["answers"]) == {*writing.FIELDS, "at", "seal"}
    assert sent.keys() == {"answers", "sent"}


def test_a_plain_ask_has_no_questions(tmp_path, local):
    put(tmp_path, invented.garden())
    local.app.state.records.look_again()
    shown = local.get("/allotment/herb-garden/data.json").json()
    assert shown["asks"][0]["guided"] is None
    assert (shown["noticed"], shown["answering"]) == ([], {"may": True, "why_not": None, "file": None, "store": False})


# --- Many at once ------------------------------------------------------------------------------------------------

AGENT = """
import sys
from delivery_pages import cli
record, who = sys.argv[1:]
for n in range(25):
    args = ["log", f"{who}-{n}"] if n % 5 else ["answer", "agents", f"q{n // 5 + 1}.{who}=yes"]
    assert cli.main([*args, "--record", record]) == 0
"""


def test_two_hundred_writes_at_once_lose_nothing(tmp_path):
    """Half from the page and half from the command, in processes of their own."""
    empty = invented.tested() | {"answers": [], "asks": [], "steps": [], "revisions": []}
    record, whos, taps = put(tmp_path, empty), ["a", "b", "c", "d"], 25
    for name, most in (("page", taps), ("agents", 5)):
        asked = [{"id": f"q{n + 1}", "text": "Lit?", "rows": whos} for n in range(most)]
        store.update(record, lambda d, n=name, a=asked: changes_guided.ask(d, n, "Try them", a, phase="all"))
    with running(settings(tmp_path, answering="this-machine")) as port:
        base = f"http://127.0.0.1:{port}"
        seal = httpx.get(f"{base}{TESTED}/data.json").json()["asks"][0]["guided"]["questions"][0]["seal"]
        command = [sys.executable, "-c", AGENT, str(record)]
        agents = [subprocess.Popen([*command, who], stdout=subprocess.DEVNULL) for who in whos]
        said = []

        def tap(who):
            with httpx.Client(headers={"Origin": base}, timeout=60) as http:
                for n in range(taps):
                    answer = {"ask": "page", "q": f"q{n + 1}", "row": who, "value": "yes", "at": MOMENT, "seal": seal}
                    said.append(http.post(f"{base}{ANSWERS}", json={"answers": [answer]}).json())

        threads = [threading.Thread(target=tap, args=(who,)) for who in whos]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert [agent.wait(120) for agent in agents] == [0] * 4
    assert [s.get("answers", s) for s in said] == [[{"state": "saved"}]] * 100
    d = store.read(record)
    for name, most in (("page", taps), ("agents", 5)):
        found = {(a.q, a.row) for a in d.answers if a.ask == name}
        assert found == {(f"q{n + 1}", who) for n in range(most) for who in whos}
    texts = {u.text for u in d.updates}
    assert {f"{who}-{n}" for who in whos for n in range(25) if n % 5} <= texts
    assert [a.state for a in d.asks] == ["answered"] * 2
    assert (record.parent / "test-results.md").read_text() == results.text(d)


def test_reading_goes_on_while_writes_wait(tmp_path, record, monkeypatch):
    monkeypatch.setattr(store, "LOCK_WAIT_SECONDS", 3)
    with running(settings(tmp_path, answering="this-machine")) as port:
        base = f"http://127.0.0.1:{port}"
        held, go_on = threading.Event(), threading.Event()
        holder = threading.Thread(
            target=lambda: store.update(record, lambda d: held.set() or (go_on.wait(20) and changes.log(d, "Slow")))
        )
        holder.start()
        held.wait(10)

        def tap():
            httpx.post(f"{base}{ANSWERS}", json={"answers": []}, headers={"Origin": base}, timeout=30)

        threads = [threading.Thread(target=tap) for _ in range(50)]
        for thread in threads:
            thread.start()
        time.sleep(0.3)
        start = time.monotonic()
        assert httpx.get(f"{base}{TESTED}/data.json", timeout=10).status_code == 200
        assert time.monotonic() - start < 2
        go_on.set()
        for thread in [holder, *threads]:
            thread.join()


def test_nothing_in_the_repo_names_a_real_team():
    """The settings are the only place for these."""
    for path in (Path(access.__file__), Path(writing.__file__)):
        assert not re.search(r"[\w-]+\.cloudflareaccess\.com", path.read_text().replace("before .cloudflare", ""))


# --- One bad answer never holds up the others --------------------------------------------------------------------


def odd_ones(local):
    """Everything that a page might get wrong in one answer, each field at a time and in twos."""
    values = {
        "ask": ["lights", "gone", "", " ", 5, None, True, ["lights"], {}, "x" * 300],
        "q": ["q1", "q2", "q3", "q6", "q9", "", 5, None, [], {"id": "q1"}],
        "row": ["Front", "front", "", "Shed", 5, None, []],
        "revision": ["2.1", "2.0", "made up", "", " ", "-x", "x" * 41, 2.1, None, [], "2.1\u2028", "\ud800"],
        "value": ["yes", "no", "", " ", "x" * 201, "\u0000", 5, -1, 1e300, 10**400, 0.1, True, None, [], {}],
        "missed": ["skipped", "never", "", 5, None, []],
        "note": ["Fine", "", " ", "\u0007", "x" * 501, 5, None, [], "\ud83d"],
        "at": [MOMENT, "", "soon", "0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-14:00", "2026-01-02", 5, None, []],
        "seal": ["00000000", "", 5, None, [], {}],
        "taps": [["00000000"]],
    }
    good = one(local, "q5", value="Shed")
    bare = {"note": "Smoke", "revision": "2.1", "at": MOMENT}
    for start in (good, bare):
        for name, odd in values.items():
            for value in odd:
                yield start | {name: value}
                yield {k: v for k, v in (start | {name: value}).items() if k != "seal"}
        for q, row in (("q1", "Front"), ("q3", None), ("q4", None), ("q6", None)):
            for value in values["value"]:
                yield one(local, q, row=row, value=value)
    yield from ("text", 5, None, [], [[]], {})
    for more in ({"row": "Front"}, {"value": "yes"}, {"missed": "skipped"}, {"ask": "gone"}):
        yield bare | {"ask": "lights"} | more


def test_no_single_answer_can_hold_up_the_rest(local, record):
    """An odd one may be taken if it makes sense."""
    odd = [o for o in odd_ones(local) if len(str(o)) < 1000]
    good, start = one(local, "q2", value="no", note="Kept"), record.read_bytes()
    assert len(odd) > 200
    for n in range(0, len(odd), 25):
        record.write_bytes(start)
        said = send(local, *odd[n : n + 25], good)
        assert said.status_code == 200, said.text
        *others, last = said.json()["answers"]
        assert last == {"state": "saved"}
        assert {a["state"] for a in others} <= {"saved", "older", "refused"}


def test_something_noticed_that_makes_no_sense(local):
    bare = {"ask": "lights", "note": "Smoke", "revision": "2.1", "at": MOMENT}
    more = ({"row": "Front"}, {"value": "yes"}, {"missed": "skipped"}, {"ask": "gone"}, {"note": " "})
    said = send(local, *(bare | one for one in more)).json()["answers"]
    assert [a.get("why") for a in said] == [
        *["it doesn't say which question it answers"] * 3,
        "this isn't asked any more",
        "there is nothing in it",
    ]


def test_what_nobody_thought_of_is_refused_alone(local, record, monkeypatch):
    """As if a check were missing: the record as a whole still says no, and only to that one."""
    monkeypatch.setattr(changes_guided, "_refusal", lambda *given: None)
    said = send(local, one(local, "q2", value="maybe"), one(local, "q5", value="Shed"), one(local, "q3", value=900))
    states = [a["state"] for a in said.json()["answers"]]
    assert states == ["refused", "saved", "refused"]
    assert "yes or no" in said.json()["answers"][0]["why"]


def test_a_layout_the_page_cannot_change_is_for_an_agent(local, record, monkeypatch):
    def cannot(text, data):
        raise store.yamltext.CannotEdit("two changes meet in the same line")

    monkeypatch.setattr(store.yamltext, "edit", cannot)
    said = send(local, one(local))
    assert (said.status_code, said.json()["code"]) == (409, "broken"), "not `try-again`, which would never end"


# --- Only what is being tested -----------------------------------------------------------------------------------


def test_nothing_is_written_where_nothing_is_tested(tmp_path, local):
    plain = put(tmp_path, invented.garden())
    local.app.state.records.look_again()
    before, files = plain.read_bytes(), sorted(plain.parent.iterdir())
    for more in ({}, {"revision": "made up 1"}, {"ask": "soil"}):
        given = {"answers": [{"note": "Smoke", "at": MOMENT} | more]}
        said = local.post("/allotment/herb-garden/answers", json=given, headers=HERE)
        assert said.json()["answers"][0]["state"] == "refused", more
    assert plain.read_bytes() == before
    assert {p.name for p in plain.parent.iterdir()} - {p.name for p in files} <= {".delivery.yaml.lock"}


def test_something_noticed_is_about_what_is_being_tested(local, record):
    note = {"note": "It hums", "at": MOMENT}
    states = [a["state"] for a in send(local, note, note | {"revision": "9.9"}).json()["answers"]]
    assert states == ["refused", "refused"]
    assert send(local, note | {"revision": "2.0"}).json()["answers"][0]["state"] == "saved", "answers name it"
    together = send(local, note | {"revision": "9.9"}, one(local, revision="9.9"))
    assert [a["state"] for a in together.json()["answers"]] == ["saved", "saved"], "in either order"


def test_two_records_at_one_address_take_no_answers(tmp_path, local, record):
    answer, copy = one(local), record.parent.parent / "copy" / "delivery.yaml"
    copy.parent.mkdir()
    copy.write_bytes(record.read_bytes())
    local.app.state.records.look_again()
    before = record.read_bytes()
    said = send(local, answer)
    assert (said.status_code, said.json()["code"]) == (409, "twice")
    assert (record.read_bytes(), copy.read_bytes()) == (before, before)
    assert data(local)["answering"] == {"may": False, "why_not": "twice", "file": None, "store": False}


# --- Clocks ------------------------------------------------------------------------------------------------------


class Phone:
    """Its clock is `fast` seconds ahead. Each answer was given some seconds ago."""

    def __init__(self, client, fast=0, says=True):
        self.client, self.fast, self.says = client, fast, says
        self.start = datetime.now(UTC)

    def clock(self, ago=0.0):
        return (self.start + timedelta(seconds=self.fast - ago)).isoformat()

    def tap(self, value, ago, q="q6"):
        return one(self.client, q, value=value, at=self.clock(ago))

    def send(self, *answers):
        body = {"answers": list(answers)} | ({"sent": self.clock()} if self.says else {})
        return [a["state"] for a in self.client.post(ANSWERS, json=body, headers=HERE).json()["answers"]]


def ok_line(record):
    found = re.findall("^(OK|REFUSED) q6", (record.parent / "test-results.md").read_text(), re.MULTILINE)
    return found[0] if found else None


@pytest.mark.parametrize("says", [True, False])
@pytest.mark.parametrize("fast", [0, 30, 3600, -30])
def test_an_answer_sent_again_never_beats_a_later_one(local, record, fast, says):
    phone = Phone(local, fast, says)
    yes, no = phone.tap("yes", 20), phone.tap("no", 18)
    assert phone.send(yes) == ["saved"]
    assert ok_line(record) == "OK"
    assert phone.send(no) == ["saved"]
    for _ in range(2):
        assert phone.send(yes) == ["older"]
        assert ok_line(record) == "REFUSED"
    assert phone.send(yes, no) == ["older", "saved"]
    assert ok_line(record) == "REFUSED"
    if fast <= 0 or says:
        assert phone.send(phone.tap("yes", 5)) == ["saved"], "a new Yes that is later counts"
        assert ok_line(record) == "OK"


@pytest.mark.parametrize("fast", [0, 30, -3600])
def test_the_same_for_a_test(local, record, fast):
    phone = Phone(local, fast)
    first, second, third = (phone.tap(value, ago, "q5") for value, ago in (("A", 20), ("B", 10), ("A", 5)))
    assert phone.send(first) + phone.send(second) + phone.send(first) == ["saved", "saved", "older"]
    assert questions(local)["q5"]["rows"][0]["answer"]["said"] == "B"
    assert phone.send(third) + phone.send(second) == ["saved", "older"]
    assert questions(local)["q5"]["rows"][0]["answer"]["said"] == "A"


def held_up(phone, answer, until):
    """Sent so many seconds ago, and here only now. So to the server it seems to have been given that much later."""
    body = {"answers": [answer], "sent": phone.clock(until)}
    return phone.client.post(ANSWERS, json=body, headers=HERE).json()["answers"][0]["state"]


def test_every_answer_that_came_is_remembered(local):
    phone = Phone(local)
    first, second, third, fourth = (phone.tap(v, ago, "q5") for v, ago in (("A", 90), ("B", 80), ("C", 70), ("D", 60)))
    assert phone.send(first, second, fourth, third) == ["saved", "saved", "saved", "older"]
    for answer, given in ((first, 90), (second, 80), (third, 70)):
        assert held_up(phone, answer, given - 1) == "older"
    assert questions(local)["q5"]["rows"][0]["answer"]["said"] == "D"


def test_a_no_said_twice_keeps_its_later_time(local, record):
    phone = Phone(local)
    assert phone.send(phone.tap("no", 10)) == ["saved"]
    assert held_up(phone, phone.tap("no", 20), 15) == "saved"
    assert held_up(phone, phone.tap("yes", 15), 14) == "older"
    assert ok_line(record) == "REFUSED"


def test_a_resent_answer_does_not_make_itself_younger(local, record):
    """It is on the way again for so long that by the server's reckoning it seems to have been given later."""
    phone = Phone(local)
    first, second = phone.tap("A", 60, "q5"), phone.tap("B", 30, "q5")
    phone.send(first)
    late = {"answers": [first], "sent": phone.clock(50)}
    assert local.post(ANSWERS, json=late, headers=HERE).json()["answers"] == [{"state": "saved"}]
    assert phone.send(second) == ["saved"]


def test_a_yes_that_was_held_up_on_the_way_does_not_beat_the_no(local, record):
    """The server never had it before, and by its reckoning it is the later one."""
    phone = Phone(local)
    yes, no = phone.tap("yes", 60), phone.tap("no", 50)
    assert phone.send(no) == ["saved"]
    late = {"answers": [yes], "sent": phone.clock(55)}
    assert local.post(ANSWERS, json=late, headers=HERE).json()["answers"] == [{"state": "older"}]
    assert ok_line(record) == "REFUSED"


@pytest.mark.parametrize("fast", [0, -600])
def test_a_yes_that_was_held_up_does_not_beat_a_no_from_chat(local, record, monkeypatch, fast):
    """The owner tapped Yes 6 seconds ago, said No in chat 2 seconds ago, and only now does the Yes arrive."""
    phone = Phone(local, fast)
    two_ago = (datetime.now(UTC) - timedelta(seconds=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    yes = phone.tap("yes", 6)
    with monkeypatch.context() as patched:
        patched.setattr(changes_guided, "now_in_seconds", lambda: two_ago)
        store.update(record, lambda d: changes_guided.answer(d, "lights", ["q6=no"]))
    assert held_up(phone, yes, 6) == "older"
    assert ok_line(record) == "REFUSED"
    [row] = questions(local)["q6"]["rows"]
    assert (row["answer"]["standing"], row["answer"]["from_chat"]) == ("ok-refused", True)
    if not fast:
        time.sleep(1.1)
        again = one(local, "q6", value="yes", at=datetime.now(UTC).isoformat())
        assert send(local, again).json()["answers"] == [{"state": "saved"}], "a Yes given after the No counts"
        assert ok_line(record) == "OK"


def test_a_no_wins_by_either_clock_and_in_the_same_second(local, record):
    phone = Phone(local)
    yes, no = phone.tap("yes", 50), phone.tap("no", 45)
    late = {"answers": [yes], "sent": phone.clock(40)}  # To the server the Yes seems to be 10 seconds old.
    assert local.post(ANSWERS, json=late, headers=HERE).json()["answers"] == [{"state": "saved"}]
    assert phone.send(no) == ["saved"]
    assert ok_line(record) == "REFUSED"
    same = phone.clock(3).split(".")[0] + "+00:00"
    phone.send(one(local, "q6", value="no", at=same), one(local, "q6", value="yes", at=same))
    assert ok_line(record) == "REFUSED"


def test_two_phones_with_different_clocks(local, record):
    behind, ahead = Phone(local, -300), Phone(local, 300)
    assert ahead.send(ahead.tap("A", 20, "q5")) == ["saved"]
    assert behind.send(behind.tap("B", 10, "q5")) == ["saved"], "though its clock says earlier"
    assert ahead.send(ahead.tap("C", 15, "q5")) == ["older"]
    assert questions(local)["q5"]["rows"][0]["answer"]["said"] == "B"
    assert ahead.send(ahead.tap("yes", 19)) == ["saved"]
    assert behind.send(behind.tap("no", 10)) == ["saved"]
    assert ok_line(record) == "REFUSED"
    assert ahead.send(ahead.tap("yes", 15)) == ["older"], "though its clock says later"
    assert ok_line(record) == "REFUSED"


@pytest.mark.parametrize("sent", ["now", "2026-01-02T10:00:00", 5, [], "0001-01-01T00:00:00+14:00"])
def test_a_time_of_sending_that_cannot_be_read(local, record, sent):
    before = record.read_bytes()
    said = local.post(ANSWERS, json={"answers": [one(local)], "sent": sent}, headers=HERE)
    assert (said.status_code, said.json()["code"]) == (400, "unclear")
    assert record.read_bytes() == before
