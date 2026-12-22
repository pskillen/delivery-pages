# Answering guided asks

What a program needs to know to show [guided asks](record.md#guided-asks) and send answers to them. The page's own testing
screens are to be built on this. Who may answer is a [setting](page.md#answering-on-the-page).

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
          "name": "Front", "key": "q1.front", "asked": true, "fine_before": false,
          "answer": {
            "revision": "2.1.0", "value": "yes", "missed": null, "said": "Yes", "standing": "expected",
            "note": null, "at": "2030-04-02T20:00:00Z", "from_chat": false
          },
          "others": []
        }]
      }]
    }
  }],
  "noticed": [{"revision": "2.1.0", "note": "The door squeaks", "at": "…", "from_chat": false, "unread": true}],
  "answering": {"may": true, "why_not": null, "file": {"path": "/…/test-results.md", "current": true}}
}
```

- `guided` is null in a plain ask.
- **`kind`** is `yes-no`, `number`, `pick`, `text` or `ok`. A `pick` also offers `Something else`, which isn't in the list.
- **`rows`** always has at least one row. Its `name` is null when the question has no rows of its own.
- **`asked`** in a row says whether it is being asked on this revision. When it isn't, and it was fine before,
  `fine_before` is true. Other rows can still be answered, except an `ok`.
- **`others`** are the answers on other revisions, the latest revision first.
- **`standing`** is `expected`, `not-expected`, `given` (nothing was expected), `skipped`, `unsure`, `ok`, `ok-refused` or
  `ok-lapsed` (a Yes that no longer counts). **Only `ok` may be shown as permission.** Never work that out from `value`.
- **`read`** is when an agent last read the answers. A newer answer clears it.
- **`answering.may`** says whether whoever asked for this may answer. If not, `why_not` is `off`, `sign-in`, `not-you`,
  `try-again`, `archived` or `finished`, as below.
- **`answering.file`** is where the results file is, for someone who may answer and only if there are guided asks. When
  `current` is false the file doesn't match the record. Sending no answers at all writes it again.

## Sending answers

`POST <repo>/<slug>/answers`, from a page of the same origin, with `Content-Type: application/json` and at most 64,000 bytes:

```json
{"answers": [
  {"ask": "try-lights", "q": "q1", "row": "Front", "revision": "2.1.0", "seal": "0cd99d5b",
   "value": "yes", "note": "After a second", "at": "2030-04-02T20:00:00Z"},
  {"ask": "try-lights", "q": "q2", "revision": "2.1.0", "seal": "2b92b1a7", "missed": "skipped", "at": "2030-04-02T20:00:07Z"},
  {"revision": "2.1.0", "note": "The door squeaks", "at": "2030-04-02T20:01:00Z"}
]}
```

- **`value`** is `"yes"` or `"no"` for `yes-no` and `ok`, a number for `number`, one of the choices for `pick`, and text for
  `text`. Instead of it, `missed` is `"skipped"` or `"unsure"`. A `note` can go with either.
- **`seal`** is that of the question that was on show. If the question has changed since, the answer is refused.
- **`revision`** is what the person really had. It must be there if the ask has one, and left out if it hasn't. It may be one
  the record doesn't know, which is then added. An `ok` can only be answered on the ask's own revision.
- **`at`** is when it was given, in UTC or with an offset, and not when it was sent. Where there is an answer already, the later
  one stays. A time in the future counts as now.
- An answer without `ask` and `q` is something noticed, one for each revision. A later one replaces it.
- Line breaks in texts become spaces. Fields that are null count as left out, and any other field is refused.
- Send the same thing again as often as you like. So keep an answer until its reply has come, and send it again if none does.

The reply has one entry for each answer, in the same order:

```json
{"answers": [{"state": "saved"}, {"state": "older"}, {"state": "refused", "why": "the answer must be yes or no"}], "file_current": true}
```

`older` means that a later answer was there already and stays. A refused answer will be refused again, so show `why` and don't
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
| 409 | `broken` | The record has a mistake that an agent must mend | Later |
| 409 | `full` | The record is as large as it can be | No |
| 413 | `too-large` | Too many bytes | In smaller parts |
| 421 | none, plain text | The page was opened under a name that isn't allowed | No |
| 503 | `try-again` | The record was in use, couldn't be written, or Cloudflare couldn't be reached | Yes |

A proxy in front may answer by itself, with a page or a redirect to its sign-in. Treat any reply that isn't JSON of this
shape as `sign-in`.

`data.json` shows new answers from the next request on. Writes wait their turn with those of the command, for up to 20
seconds. An answer doesn't change the delivery's `updated`, so that the page can still tell that its agents have gone quiet.
