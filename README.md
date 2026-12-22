# delivery-pages

A live window into how a piece of work is progressing when AI agents are doing most of it.

Each delivery is one YAML file. Agents change it through a small command, `delivery`, which refuses changes that don't add
up. A read-only page draws the diagram, what needs you, what's happening now and next, and the documents. Nobody redraws
diagrams by hand, so they can't go stale.

**Status: just started.** The record format and command come first, then the page. There is nothing to install yet.

Built for my own use and shared as is. The page has no login of its own: put one in front of it before exposing it beyond
your own machine.

[MIT](LICENSE)
