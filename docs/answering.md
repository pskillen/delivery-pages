# Answering guided asks

What a program needs to know to show [guided asks](record.md#guided-asks) and send answers to them. The page's own
[testing screens](page.md#testing-on-the-page) work this way. Who may answer is a [setting](page.md#answering-on-the-page).

## What there is to show

`GET <repo>/<slug>/data.json` has everything about one delivery. These parts are for guided asks:

```json
{
  "revisions": [{"id": "2.1.0", "title": "Brighter lamps", "on": "The shed", "look": "On the door", "added": "…", "by": null}],
  "asks": [{
    "id": "try-lights", "step": "try-lights", "text": "Try the new lights", "state": "open", "answer": null,
    "guided": {
      "setup": "Wait until dark.", "revision": "2.1.0",
      "asked": 3, "answered": 1, "summary": "1 as expected, 2 not answered",
      "read": null, "unread": true,
      "questions": [{
        "id": "q1", "text": "Do the lights come on?", "kind": "yes-no", "seal": "0cd99d5b",
        "pick": [], "expect": "yes", "suggest": null, "unit": null, "min": null, "max": null,
        "rows": [{
          "name": "Front", "key": "q1.front", "asked": true, "fine_before": false, "fine_on": null,
          "answer": {
            "revision": "2.1.0", "value": "yes", "missed": null, "said": "Yes", "standing": "expected",
            "note": null, "at": "2030-04-02T20:00:00Z", "from_chat": false, "replaced": []
          },
          "others": []
        }]
      }]
    }
  }],
  "noticed": [{"ask": "try-lights", "revision": "2.1.0", "note": "The door squeaks", "at": "…", "from_chat": false, "unread": true}],
  "answering": {"may": true, "why_not": null, "file": {"path": "/…/test-results.md", "current": true}, "store": true}
}
```

- `guided` is null in a plain ask.
- **`kind`** is `yes-no`, `number`, `pick`, `text` or `ok`. A `pick` also offers `Something else`, which isn't in the list.
- **`rows`** always has at least one row. Its `name` is null when the question has no rows of its own. Only a
  `yes-no` question can have them.
- **`asked`** in a row says whether it is being asked on this revision. When it isn't, and it was fine before,
  `fine_before` is true and `fine_on` is the revision it was fine on, or null if that has none. It is false if the last answer
  on any other revision wasn't fine. Other rows can still be answered, except an `ok`.
- **`others`** are the answers on other revisions, the latest revision first.
- **`replaced`** is what the person had answered here, in words, if an agent wrote down another answer from chat before anyone
  had read it.
- **`standing`** is `expected`, `not-expected`, `given` (nothing was expected), `skipped`, `unsure`, `ok`, `ok-refused` or
  `ok-lapsed` (a Yes that no longer counts). **Only `ok` may be shown as permission.** Never work that out from `value`.
- **`read`** is when an agent last read the answers. A newer answer clears it.
- **`answering.may`** says whether whoever asked for this may answer. If not, `why_not` is `off`, `sign-in`, `not-you`,
  `try-again`, `archived`, `finished` or `twice`, as below.
- **`answering.file`** is where the results file is, for someone who may answer and only if there are guided asks. When
  `current` is false the file doesn't match the record. Sending no answers at all writes it again.
- **`answering.store`** is true when a guided ask is open here and whoever asked may answer it. The page then
  [keeps itself on the phone](page.md#testing-without-a-signal).

### A withdrawn ask

When an ask's `state` is `withdrawn`, its rows can still say `asked`, but it takes no answers. Show what there is and offer
nothing. Something noticed can still be sent with it.

### Another revision than the one asked about

The person may have another one than the ask's `revision`, and answer for that. Then:

- `answer`, `asked`, `answered` and `summary` are only about the ask's own revision. For the other one, look in each row's
  `others` for the answer with that `revision`, and count those yourself.
- Those answers never close the ask, whatever their number. So say "9 answered on 2.0.0", rather than "9 of 9, done". It is
  the agent who decides what to do with them.
- An `ok` can't be answered on it. Don't offer that.
- Names that differ only in capitals are the same revision. The record's way of writing it is kept, so read `data.json`
  again after sending.

### Judging an answer before it is sent

The server judges every answer it takes, in `standing`. To show at once that one wasn't expected, also without a signal,
work it out like this. `expect` is always text or null.

| `kind` | `expect` | As expected when |
|---|---|---|
| any | null | Nothing is expected, so there is nothing to judge |
| `yes-no` | `yes` or `no`, never null | `value` is the same |
| `number` | `5` | `value` is 5 |
| | `1 or more`, `5 or less` | `value` is 1 or more, or 5 or less |
| | `1 to 5` | `value` is from 1 to 5, both included |
| `pick`, `text` | any text | `value` is the same, whatever its capitals and the spaces around it |
| `ok` | always null | Never judge it |

Numbers may have a sign and decimals: `-3.5 to +3.5`. `skipped` and `unsure` aren't judged. `suggest` is only a hint. Before
sending, a number must also be within `min` and `max`, both included, where these aren't null.

## Sending answers

`POST <repo>/<slug>/answers`, from a page of the same origin, with `Content-Type: application/json` and at most 64,000 bytes:

```json
{"sent": "2030-04-02T20:01:30Z", "answers": [
  {"ask": "try-lights", "q": "q1", "row": "Front", "revision": "2.1.0", "seal": "0cd99d5b",
   "value": "yes", "note": "After a second", "at": "2030-04-02T20:00:00Z"},
  {"ask": "try-lights", "q": "q2", "revision": "2.1.0", "seal": "2b92b1a7", "missed": "skipped", "at": "2030-04-02T20:00:07Z"},
  {"ask": "try-lights", "revision": "2.1.0", "note": "The door squeaks", "at": "2030-04-02T20:01:00Z"}
]}
```

- **`value`** is `"yes"` or `"no"` for `yes-no` and `ok`, a number for `number`, one of the choices for `pick`, and text for
  `text`. Instead of it, `missed` is `"skipped"` or `"unsure"`. A `note` can go with either.
- **`seal`** is that of the question that was on show. If the question has changed since, the answer is refused.
- **`revision`** is what the person really had. It must be there if the ask has one, and left out if it hasn't. It may be one
  the record doesn't know, which is then added. An `ok` can only be answered on the ask's own revision.
- **`at`** is when it was given by the page's own clock, in UTC or with an offset, and not when it was sent. Where there is an
  answer already, the later one stays.
- **`sent`** is what the same clock says as the request goes out: set it anew each time. The server takes the difference from
  its own clock off every `at`, so a clock that is wrong does no harm. Without it, `at` is taken as it is, and a time in the
  future counts as now.
- **An `ok` errs on the side of No.** A Yes takes the place of anything else only if it is later by the server's reckoning and by
  the page's own clock, to the second, also when the other answer came from chat. Otherwise the reply is `older`. Anything else takes the place of a Yes if it is as late
  by either.
- **Something noticed** is an answer without `q`. It carries a `note`, `at`, the `revision` if there is one, and best also the
  `ask` it was written under: there is one from the page for each ask and revision, and a later one replaces it. It can't have
  a `row`, `value` or `missed`. A guided ask must be about that revision or have answers on it, and answers in the same request
  count. What agents write down from chat is kept apart, and never replaces it.
- Line breaks in texts become spaces. Fields that are null count as left out, and any other field is refused.
- Send the same thing again as often as you like. So keep an answer until its reply has come, and send it again if none does.
  Keep its `at`, `value`, `missed` and `note` exactly as they were: that is how the server knows it has had it before, and
  leaves alone what has come since.

The reply has one entry for each answer, in the same order:

```json
{"answers": [{"state": "saved"}, {"state": "older"}, {"state": "refused", "why": "the answer must be yes or no"}], "file_current": true}
```

`older` means that a later answer was there already and stays, so don't send it again: `data.json` has what counts. If the later
one came from chat, yours is kept beside it for the agent to read. A refused answer will be refused again, so show `why` and don't
repeat it. The others are saved all the same. `file_current` says whether the results file could be written too; if it
couldn't, the answers are still safe in the record.

If nothing could be taken, the status says so, with `{"code": "…", "why": "…"}`. `why` is for people.

| Status | `code` | Meaning | Send it again? |
|---|---|---|---|
| 400, 415 | `unclear` | It isn't JSON of this shape | No |
| 401 | `sign-in` | The sign-in is missing or has ended | After signing in |
| 403 | `off` | Answering is off | No |
| 403 | `elsewhere` | It didn't come from the page itself | No |
| 403 | `not-you` | Signed in as someone who may not answer, or not on this machine | No |
| 404, 409 | `gone` | There is no such delivery now | No |
| 409 | `archived`, `finished` | It takes no more answers | No, unless it is reopened |
| 409 | `broken` | The record has a mistake, or a layout, that an agent must mend | Later |
| 409 | `twice` | Two records claim this address, and an agent must rename one | Later |
| 409 | `full` | The record is as large as it can be | No |
| 413 | `too-large` | Too many bytes | In smaller parts |
| 421 | none, plain text | The page was opened under a name that isn't allowed | No |
| 503 | `try-again` | The record was in use, couldn't be written, or Cloudflare couldn't be reached | Yes |

### No signal, or signed out?

When the sign-in at a proxy has ended, the proxy answers by itself with a redirect to its sign-in page, on another site. The
page's security policy lets `fetch` go nowhere else, so by default this fails with the same `TypeError` as having no signal,
and the answers would wait for ever. Ask for the redirect itself, in every request to this address and for `data.json`:

```js
const reply = await fetch("answers", { method: "POST", redirect: "manual", headers, body });
if (reply.type === "opaqueredirect") signInAgain();
```

- **`reply.type` is `opaqueredirect`** (its `status` is 0): the sign-in has ended. This server never redirects these two
  addresses itself. Keep the answers, say "Sign in again to send 9 answers", and offer to load the page anew, which leads to
  the sign-in. A copy of the page kept on the phone must not answer that load while there is a signal.
- **`fetch` fails:** there is no signal, or the server can't be reached. Keep the answers and try again later.
- **A reply that isn't JSON of this shape:** something in between answered. A 401 or 403, or a page of HTML with status 200, is
  most likely a sign-in, so treat it like one. Treat a 5xx like having no signal.
- **JSON with the code `sign-in`:** as the first.

`data.json` shows new answers from the next request on. Writes wait their turn with those of the command, for up to 20
seconds. An answer doesn't change the delivery's `updated`, so that the page can still tell that its agents have gone quiet.
