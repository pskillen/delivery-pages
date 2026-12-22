# The page

`delivery serve` shows every delivery it can find on one read-only web page: what needs you, a diagram of where each phase
stands, what is happening now and next, and the documents. It is made for a phone first.

> **There is no login.** Anyone who can reach the address can read every delivery and its documents. By default only your own
> machine can. Before opening it to anything else, put a proxy with a login in front of it.

## Start it

The page needs a few more packages than the command, so it is an extra:

```sh
uv tool install "delivery-pages[page] @ git+https://github.com/pskillen/delivery-pages"
delivery serve
```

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
| `state` | `DELIVERY_STATE` | `~/.local/state/delivery` | Where it keeps the one thing it writes: when you last looked at each delivery |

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

## What it shows

- **Home** lists every delivery by repo: those that need you, those being worked on, and finished ones. A delivery's address is
  `<repo>/<slug>/`. If two records claim the same address, the page shows the one changed last and says so.
- **The diagram** draws itself from the record. Phases run from top to bottom, and those that can run at the same time share a
  row. Finished and far-off phases are folded, and so are more than three finished steps in a phase under way. An arrow that
  would pass over a row runs down the side. An arrow that others already imply is left out.
- **Tap a step** for its question, outcome, stages, agents, pull requests and documents.
- **A step owned by another delivery** shows how that delivery stands, if the page can find its record.
- **Since you last looked** counts from the end of your last visit, on any device. A visit ends after half an hour away.
- **Documents** show Markdown and plain text, simply. Pictures and links between files don't work yet.
- **A broken record** keeps its last good version on show, with a warning that says what is wrong. The page remembers good
  versions only while it is running. Home lists a record that has had none under "Can't be read", and its address says what is
  wrong.
