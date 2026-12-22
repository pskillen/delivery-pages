# The page

`delivery serve` shows every delivery it can find on one web page: what needs you, a diagram of where each phase
stands, what is happening now and next, and the documents. It is made for a phone first.

> **There is no login.** Anyone who can reach the address can read every delivery and its documents. By default only your own
> machine can. Nobody can change anything, unless you turn on [answering](#answering-on-the-page). Before opening it to anything else, put a proxy with a login in front of it.

## Start it

The page needs a few more packages than the command, so it is an extra:

```sh
uv tool install "delivery-pages[page] @ git+https://github.com/pskillen/delivery-pages"
delivery serve
```

When you upgrade the server, upgrade the `delivery` command that your agents use too. An older one works on the same records,
but keeps no copies of the versions it publishes, and doesn't notice when only a picture in a document has changed.

Then open <http://127.0.0.1:8642/>. Started like this, it shows the deliveries of the repo you are in. To show those of every repo,
say where they are:

```sh
delivery serve --records "~/code/*/tmp/*"
```

Quote the pattern, so that the shell leaves it alone. New records appear, and changes show, within a few seconds.

## Settings

In `~/.config/delivery/config.toml`, or as variables, which win. Options given to `delivery serve` beat both.

| Setting | Variable | Default | Meaning |
|---|---|---|---|
| `records` | `DELIVERY_RECORDS` | the current repo's `tmp/*` | A list of patterns for record files or their folders. A `*` stands for one folder level, and `**` isn't allowed, so whole code trees are never searched. In the variable, put `:` between patterns |
| `host` | `DELIVERY_HOST` | `127.0.0.1` | The address to listen on |
| `port` | `DELIVERY_PORT` | `8642` | |
| `allowed-hosts` | `DELIVERY_ALLOWED_HOSTS` | none | Names the page may be opened under, besides this machine's own. See below |
| `quiet-hours` | `DELIVERY_QUIET_HOURS` | `2` | How long a step may be active with no change before the page says it has gone quiet |
| `state` | `DELIVERY_STATE` | `~/.local/state/delivery` | Where it keeps all that it writes: when you last looked at each delivery, and copies of finished ones |
| `archive-limit` | `DELIVERY_ARCHIVE_LIMIT` | `2000` | How many megabytes the copies of finished deliveries may take together |
| `answering` | `DELIVERY_ANSWERING` | `off` | Who may answer guided asks: `off`, `this-machine` or `cloudflare-access`. See below |
| `access-team`, `access-audience`, `access-email` | `DELIVERY_ACCESS_TEAM` and so on | none | For `cloudflare-access` only, and all three are needed there |
| `forwards` | `DELIVERY_FORWARDS` | none | Old addresses that lead to deliveries here. See below |

```toml
records = ["~/code/*/tmp/*", "~/work/*/notes/*"]
allowed-hosts = ["pages.example"]
```

## Behind a proxy

Every address the page uses is relative, so it works under any prefix as long as the proxy removes the prefix:

```nginx
location = /deliveries {
    absolute_redirect off;  # Otherwise nginx sends people to its own port.
    return 302 /deliveries/;
}
location /deliveries/ {
    proxy_pass http://127.0.0.1:8642/;
    proxy_set_header Host $host;
}
```

Put the public name in `allowed-hosts`. Requests under any other name are refused, because otherwise a website could point a
name of its own at your machine and read the page through your browser.

### Old addresses

If your notes used to be served somewhere else, their old links can lead to the same files here. Say which old address belongs
to which delivery, with the new address as a browser sees it, prefix included:

```toml
forwards = ["/notes/herb-garden=/deliveries/allotment/herb-garden"]
```

Then `/notes/herb-garden/plans/beds.md` leads to that file, as a published document if it is one, and `/notes/herb-garden/`
and its `PROGRESS.md` lead to the delivery's page. If a delivery here has the same address, that comes first. In
`DELIVERY_FORWARDS` a `:` separates one forward from the next, so one that leads to a full `https://` address can only stand
in the settings file. The proxy must pass the old addresses on whole:

```nginx
location /notes/herb-garden/ {
    proxy_pass http://127.0.0.1:8642;  # Without a slash at the end, so that the prefix stays.
    proxy_set_header Host $host;
}
```

## Answering on the page

A [guided ask](commands.md#guided-asks-having-something-tried) can take its answers from the page, on the
[testing screens](#testing-on-the-page). They go to [the one address](answering.md) that changes a delivery, which can only
add or replace answers to guided asks. It is off unless you say who may use it. Whoever may not answer sees the questions and
answers as text:

| `answering` | Who may answer |
|---|---|
| `off` | Nobody |
| `this-machine` | Anyone using this computer. For a page that only this computer can open: the server won't start if `host` or `allowed-hosts` let others in, and it refuses what a proxy passes on. **A proxy that hides itself can't be told from this computer**, so never put one in front |
| `cloudflare-access` | One person, who has signed in through [Cloudflare Access](https://developers.cloudflare.com/cloudflare-one/policies/access/) |

```toml
answering = "cloudflare-access"
access-team = "example-team"            # The name before .cloudflareaccess.com.
access-audience = "0123456789abcdef"    # The application's audience (AUD) tag.
access-email = "gardener@garden.example"
```

With Cloudflare Access, every answer must come with the token that Access adds for someone who signed in. The server checks
its signature against Cloudflare's published keys, then its team, audience, times and email address. So nobody can answer by
reaching the server some other way, not even from the same machine. It has to be able to reach
`<team>.cloudflareaccess.com` for the keys. The proxy must pass on the `Cf-Access-Jwt-Assertion` and `Host` headers.

Whatever the setting, answers must come from the page itself: another website can't send them through your browser.

**What this doesn't protect against.** Reading still needs no login of its own. Any program that can write the record's
folder can write an answer into the record, and an agent that says the owner agreed in chat (`--ok-in-chat`) is believed.
These lines are marked "from chat" in the results. An answer is as good as the machine and the agents on it.

**Upgrade first.** Upgrade the command and the page's server together, before anyone writes a guided ask. Add these settings
after that, as an older version refuses a settings file with names it doesn't know.

## Testing on the page

**Start testing**, under Needs you, goes through the open questions one at a time.

- **First it asks which revision you have**, and says where that shows. If it is another one, pick it or type what it shows.
  Answers about it are kept apart, and the questions stay open for the agent to decide about.
- **An answer as expected moves on by itself.** Any other stays, and asks what happened. A note is always optional. It
  goes with an answer, and until there is one the page says that it isn't sent. At an OK it goes only with a tap on Yes or No.
  Not sure means that you tried and couldn't say, and Skip that you didn't try.
- **Change** takes you back to your last answer, and All questions shows every one. The browser's Back goes back one screen.
  What you typed without saving is saved when you leave the question, or stays in its box if it can't be.
- **OK to go ahead** shows the whole of what is asked. Only a Yes there is permission, and only for what it says. It is never
  part of "I'm not testing the other 4", and shows as given only once the server has it. Yes and No work a second after the
  request appears, so that a tap meant for the question before can't answer it.
- **Copy for the agent** gives you a line to paste into the agent's chat, with the path of the results file and every OK in
  full. It shows once all your answers have arrived. You can stop early and copy what there is.
- **A new revision** asks again only what wasn't fine. If one arrives while you are testing, your answers stay with the one you
  have, and the page says that there is a newer one.

**How this revision is doing** and **All results** compare what was found, also for those who may not answer.

**When it can't send**, the page keeps each answer in the browser's storage until the server has it, says how many are "not
sent yet", and tries again by itself while it is open. Reloading or closing it loses nothing. When your sign-in at a proxy has ended, it says so and offers to sign in again. Answers that can't count any more,
such as to a question that was withdrawn or on a finished delivery, stay with the reason until you copy or remove them.

## Testing without a signal

Open the delivery once where there is a signal, and wait for "**Saved on this phone, so it works without signal**" under Start
testing. From then on that delivery opens without a signal too, also after the browser was closed. Open the delivery itself,
from its tab or a bookmark: the list of all deliveries and the documents aren't saved.

- **Your answers go when there is a signal and the page is open.** A closed page can't send. Open it again when you are back,
  and wait until it says "✓ Sent".
- **Without a signal** the page says that it is a stored one, and from when. What agents changed since then shows once the
  signal is back. An answer that no longer counts, because the question was withdrawn or reworded or the delivery finished,
  stays with the reason, as above.
- **With a signal** you always get the live page, or the sign-in page if your sign-in has ended. The stored one is only for when
  no answer comes: none at all, or none in 8 seconds.
- **If it can't be saved**, the page says why. Then keep it open while you are out. Browsers allow it only at an `https` address
  or on `localhost`, and some don't in a private window.

**What is stored on the phone:** this page, its own scripts and styles, and what the page shows about this one delivery
(`data.json`). Never documents, other deliveries or a sign-in page. Anyone who can use the browser on that phone can read it,
also after your sign-in has ended.

**For how long:** until there is no open guided ask any more, because all are answered and sent, or withdrawn, or the delivery is
finished. It goes the next time you open this page or the list of all deliveries with a signal. A copy that hasn't been brought
up to date for 14 days no longer opens, and is deleted when you next open any page here. The browser may delete it sooner, if
the phone runs out of room. Answers not sent yet are kept apart from this, without a limit.

**To get rid of it:** answer what is asked, or have the agent withdraw it, and open the page once more with a signal. Or clear
this site's data in the browser. That also clears answers that haven't been sent, and whatever other sites under the same name
have stored.

**How it works, and how to turn it off.** A small script that the browser keeps, a service worker, opens the stored page. There
is one for each delivery that has an open guided ask, at `<repo>/<slug>/worker`, and it sees nothing outside that delivery's
address. With `answering` off, or nothing guided open, that address gives out a script that deletes the stored page and removes
itself. Browsers ask for it again at each visit, and so does the list of all deliveries, which no worker sees. So if one ever
stands in the way, set `answering = "off"`, restart the server, and open that list once with a signal. Don't let a proxy cache
the address.

## After an upgrade

- **Each version of the page's own scripts and styles has its own address**, `web/<version>/`, where the version is a sum of
  all those files. Every page names the ones it belongs to. So browsers and proxies may keep these files for good, and a
  normal reload brings the new version. Pages and data are never kept unasked, except to [test without a
  signal](#testing-without-a-signal).
- **The server reads these files once, when it starts.** Restart it after an upgrade. It has only its own version, and answers
  404 for any other.
- **A page stored on a phone** is replaced the next time it is opened with a signal.
- **An open page notices**, because `data.json` says which version the server has (`page`). It then reloads itself and shows the
  same place. It doesn't while you are testing, have a drawer open, are in one of the lists on home, have selected text, or have
  typed something that isn't saved. Then a line with a **Reload** button says that there is a new version, and the page reloads
  itself when you are done.
  Unsent answers and what you typed on the testing screens are still there afterwards. If the browser can't store them, the
  button waits until your answers are sent.
- **It tries once for each version.** If something in between keeps sending the old page, the line stays.
- **An open document** doesn't ask for data, so it stays as it is until you reload it or go to another page.

## What it shows

- **Home** lists every delivery, with when its record last changed. **Group by** puts them under how they stand, under their repo
  or in one list, and **Sort by** puts the last updated or the names from A to Z first. Finished ones always come last. The
  browser remembers your choice on that device.
- **How a delivery stands** on home: *Needs you* has an open ask, and *On hold* means that all that is left is parked, blocked or
  waiting on such a step. Any other that isn't finished is under *Working*.
- **A delivery's address** is `<repo>/<slug>/`. If two records claim the same address, the page shows the one changed last and says
  so.
- **The diagram** draws itself from the record. Phases run from top to bottom, and those that can run at the same time share a
  row. Finished and far-off phases are folded, and so are more than three finished steps in a phase under way. An arrow that
  would pass over a row runs down the side. An arrow that others already imply is left out.
- **Tap a step** for its question or guided questions with the answers so far, outcome, stages, agents, pull requests and documents.
- **A step owned by another delivery** shows how that delivery stands, if the page can find its record.
- **Since you last looked** counts from the end of your last visit, on any device. A visit ends after half an hour away.
- **A record over 256 KB**, about 2,000 updates, counts as broken, because reading junk of that size would hold up the page.
- **A broken record** keeps its last good version on show, with a warning that says what is wrong. The page remembers good
  versions only while it is running. Home lists a record that has had none under "Can't be read", and its address says what is
  wrong.

## Documents

The page shows Markdown with tables, checklists, footnotes, coloured code, pictures, recordings and Mermaid diagrams, and
plain text, YAML, JSON, CSV and logs as they are. Checklists are only for looking at. HTML inside Markdown works if it is
harmless, such as `<details>`. Other tags go and leave their text, and scripts, styles, drop-down lists and `<svg>` go with
all that is in them. Words in brackets, such as `<slug>` or `<base branch>`, stay as text. So does a tag that is only half
there, such as a `<p>` that nothing closes, unless it has an attribute with a `=` or is a `<br>`, `<hr>` or `<wbr>`. Pictures
from other sites become links, because the page loads nothing from anywhere else.

- **Versions.** `delivery doc publish` keeps a copy of each version with its pictures, and the document links to them all. If
  you approved an earlier one, it says so. The page shows the published version, and says when the file has changed since.
- **Diagrams** too wide to read at the page's width scroll sideways, with a button to see the whole.
- **Links between files** work, whether or not the other file was published.
- **Other files**, on the Documents tab, lists the notes, pictures and mock-ups in the delivery's folder that nobody published.
- **HTML mock-ups** run their scripts in a sealed frame, also when you open one on its own. A mock-up can't read the rest of
  the site, such as other documents, or do anything there. **But its script can send out what the mock-up itself holds**, if
  it is written to. The known ways out are closed as far as they can be, but a page's policy doesn't cover them all: WebRTC,
  by which browsers call each other, is closed only in part, and `<link rel="prerender">` in Chrome and its relatives not at
  all. So put no secret in a mock-up whose scripts you don't trust. Its pictures, styles and scripts are put into it as it is
  sent, so those from other sites, and addresses that a script makes up, don't work. What it stores is forgotten when you
  leave.
- **Limits.** Text over 2 MB isn't shown, nor HTML over 32 MB with its parts. Laying out a document may take 10 seconds; one
  that needs more is shown as plain text, with a note, and so is one that arrives while ten others over 50 KB are being laid
  out. Smaller documents and other pages don't wait for those.

**What is never served:** anything hidden, such as `.env`; data files called something like a secret, such as
`credentials.json`, or in a folder called so, such as `secrets`; other kinds of file; clones, worktrees and folders of code,
such as `src` and `node_modules`, even if someone published a file in one; and anything that a symbolic link leads to outside
the delivery's folder. A hard link can't be told from an ordinary file, and a name is only a hint, so keep secrets out of the
folder.

## After a delivery is finished

The server copies each finished delivery to `archive` in its `state` folder: the record, `test-results.md` if
it has guided asks, the versions of its documents, and the other files the page lists, up to 100 MB of those for each delivery, the smallest first. When the folder has gone, the
page shows the copy at the same address.

- **Before you delete the folder**, look at the top of the delivery's page. It says "Kept" when all that the page shows is in
  the copy, usually within half a minute of finishing. Until then it says what isn't, or to leave the folder where it is, and
  why.
- **If the server was down** when the delivery was finished, it makes the copy when it next starts. If the folder went before
  that, there is nothing to copy, and the delivery is lost from the page.
- **Later changes** to the folder take back "Kept" at once and are added within half a minute. Files that go from it stay in
  the copy. If the delivery is reopened and finished again, a whole new copy takes the old one's place.
- **A name used again.** When another delivery gets the name of a finished one, the copy of the first moves to an address
  that has the day it was finished in it, such as `allotment/herb-garden.2030-05-01/`, and home lists both. The page tells
  the two apart by the dated updates, questions, steps and documents in their records. So the same happens to the old copy of
  a delivery that was reopened, if its record has lost most of those or its folder has lost versions of documents.
- **A first copy that was cut off**, by a full disk or a restart, is finished later. If it holds anything that the folder no
  longer has, it may be of an earlier delivery, so it moves to `<slug>.earlier` in the archive, which the page doesn't show.
- **A copy that can't be read** is left as it is, and the page says that its delivery can't be copied.
- **Space.** All copies together may take 2,000 MB (`archive-limit`). When that is full, the page keeps what it has, copies
  nothing more, and says so on the deliveries it couldn't copy. It never deletes a copy to make room. To do that yourself,
  delete its folder, `archive/<repo>/<slug>`.
- **Only finished deliveries** are copied. An unfinished one goes from the page with its folder.
