"""The `delivery` command: turns arguments into one change, one line of output and an exit code."""

import argparse
import dataclasses
import hashlib
import os
import re
import sys
import tempfile
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path, PurePosixPath

from . import changes, files, find, show, store, versions
from . import words as w
from .rules import ID
from .settings import Settings
from .store import Change, Refused

GUIDE = """\
a delivery from start to finish:
  delivery new herb-garden --title "Plant a herb garden"
  cd tmp/herb-garden            # or: export DELIVERY_RECORD=tmp/herb-garden
  delivery phase add beds "Raised beds" --led-by builder --milestone "Beds planted"
  delivery step add layout "Bed layout" --phase beds --kind build
  delivery stage layout build start --agent Opus --session s1
  delivery stage layout build done
  delivery stage layout check start --agent Sonnet --session s2
  delivery stage layout check pass --agent Sonnet --session s2
  delivery finish

Each command prints one line. On failure it exits with 1, writes nothing and says how to put it right.
`delivery <command> --help` explains each command.
"""

STAGE_HELP = """\
stages run in the order plan, build, check, and fix if the check fails:
  plan, build, fix   start, then done
  check              start, then pass or fail (start may be left out)

A build step's status comes from its stages. It is done when a check has passed.
A step on hold refuses every stage until `delivery step resume <step>`.
Starting Build also finishes Plan, unless the phase is planner-led and nobody has planned yet.
Starting Fix sends Check back to todo, so every fix is checked.
The session that checks can't be one that built or fixed. Use each agent's real session id, or a name of its own if
it has none; never one name for two agents.
If a new agent takes over an active stage, start the stage again with its --session.
"""


SERVE_HELP = """\
Show every delivery on a read-only web page that keeps itself up to date.

Without --records, or `records` in the settings, it shows the deliveries of the repo you are in. A pattern names record
files or their folders, such as "~/code/*/tmp/*". Quote it, so that the shell leaves it alone.

There is no login. Anyone who can reach the address can read every delivery and its documents.
"""


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        print(args.run(args))
    except Refused as refused:
        print(f"delivery: {refused}", file=sys.stderr)
        return 1
    except BrokenPipeError:  # The reader, such as `head`, has seen enough.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    except Exception as error:  # A mistake in this program. An agent can act on one line better than on a traceback.
        print(f"delivery: that didn't work ({type(error).__name__}: {error}). Please report it", file=sys.stderr)
        return 1
    return 0


# --- What each command does --------------------------------------------------------------------------------------


def _record(args: argparse.Namespace) -> Path:
    return find.find_record(getattr(args, "record", None), os.environ, Path.cwd(), Settings.load(os.environ))


def _given(args: argparse.Namespace) -> dict:
    return {k: v for k, v in vars(args).items() if k not in ("run", "record", "change")}


def _change(args: argparse.Namespace) -> str:
    change: Change = lambda data: args.change(data, **_given(args))  # noqa: E731
    return store.update(_record(args), change)


def _edit(args: argparse.Namespace) -> str:
    if all(value is None for name, value in _given(args).items() if name != "name"):
        raise Refused("say what to change. See --help for the options")
    return _change(args)


def _new(args: argparse.Namespace) -> str:
    if not ID.fullmatch(args.slug):
        raise Refused(
            f"the slug can't be {args.slug!r}. Use small letters, digits and single hyphens, such as herb-garden"
        )
    cwd = Path.cwd()
    if args.dir:
        folder = cwd / Path(args.dir).expanduser()
    else:
        folder = find.repo_root(cwd) / Settings.load(os.environ).folder / args.slug
    folder = folder.resolve()
    if above := find.records_above(folder):
        raise Refused(f"{above[0]} already covers that folder. Use it, or choose another folder with --dir")
    path = folder / w.RECORD_NAME
    store.create(path, changes.new(args.slug, args.repo or find.repo_name(cwd), args.title))
    return f"created {path}. Work in that folder, or set DELIVERY_RECORD to it"


def _publish(args: argparse.Namespace) -> str:
    record = _record(args)
    folder = record.resolve().parent
    file, path = _document(args.path, folder)
    try:
        with files.opened(file) as opened:
            content = opened.read()
        parts = versions.parts(folder, path, content)
    except OSError as error:
        raise Refused(f"can't read {error.filename or file}: {error.strerror}") from error
    heading = re.search(rb"^# +(.+)", content, re.MULTILINE) if file.suffix == ".md" else None
    given = _given(args) | {
        "path": path,
        "content_hash": f"sha256:{hashlib.sha256(content).hexdigest()}",
        "default_title": heading[1].rstrip(b" #").decode("utf-8", "replace").strip() if heading else None,
    }

    stood_at = 0
    aside = None

    def publish(data: store.Data) -> str:
        nonlocal stood_at
        doc = changes.doc_for(data, path, args.name)
        stood_at = doc["version"] if doc else 0
        same = not doc or versions.same_parts(folder, doc["id"], doc["version"], path, parts)
        return changes.doc_publish(data, **given, same_parts=same)

    def keep(data: store.Data) -> None:
        nonlocal aside
        doc = changes.doc_for(data, path, args.name)
        # An unchanged document gets a copy too, if it was published before copies were kept.
        if doc["version"] != stood_at or not versions.copy_of(folder, doc["id"], doc["version"]):
            aside = versions.set_aside(folder, doc["id"]) if not stood_at else None
            versions.keep(folder, doc, content, parts)

    said = store.update(record, publish, keep) + parts.note()
    return said + (f". The copies of an earlier document with this id are in {aside}" if aside else "")


def _document(given: str, folder: Path) -> tuple[Path, str]:
    """The file, and its path from the record's folder. `given` may start from here or from the record's folder."""
    found = {p.resolve() for p in (Path.cwd() / given, folder / given) if p.is_file()}
    if not found:
        raise Refused(f"there is no file {given}, here or in {folder}")
    inside = sorted(p for p in found if p.is_relative_to(folder))
    if not inside:
        raise Refused(f"{given} is outside the record's folder, {folder}. Copy it in first")
    if len(inside) > 1:
        raise Refused(f"{given} could be {inside[0]} or {inside[1]}. Give the full path")
    if inside[0].parent == folder and inside[0].name.removeprefix(".").startswith(w.RECORD_NAME):
        raise Refused(f"{given} is the record or one of its working files, not a document")
    if files.private(str(inside[0].relative_to(folder))):
        raise Refused(f"{given} is hidden, or named like something secret, so it can't be a document. Rename it first")
    path = str(PurePosixPath(inside[0].relative_to(folder)))
    if files.in_code(folder, path, inside[0]):
        raise Refused(f"{given} is in a clone or a folder of code, which the page never shows. Copy it out first")
    return inside[0], path


def _check(args: argparse.Namespace) -> str:
    path = _record(args)
    delivery = store.read(path)
    return f"ok: {path} ({len(delivery.phases)} phases, {len(delivery.steps)} steps)"


def _show(args: argparse.Namespace) -> str:
    delivery = store.read(_record(args))
    if not args.markdown:
        if args.output:
            raise Refused("--output goes with --markdown")
        return show.text(delivery, args.all)
    page = show.markdown(delivery)
    if not args.output:
        return page.rstrip("\n")
    _write(Path(args.output), page)
    return f"wrote {args.output}"


def _write(path: Path, text: str) -> None:
    """Replaces the file in one go, so nobody reads half a page."""
    path = path.resolve()
    try:
        handle, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                os.fchmod(file.fileno(), store.mode_for(path))
                file.write(text)
            os.replace(name, path)
        except BaseException:
            Path(name).unlink(missing_ok=True)
            raise
    except OSError as error:
        raise Refused(f"can't write {path}: {error.strerror}") from error


def _serve(args: argparse.Namespace) -> str:
    try:
        from .page import server
    except ModuleNotFoundError as error:
        raise Refused(
            f"the page needs {error.name}, which isn't installed. Install delivery-pages with its `page` extra: "
            f'uv tool install "delivery-pages[page] @ git+https://github.com/pskillen/delivery-pages"'
        ) from error
    given = {name: getattr(args, name) for name in ("host", "port") if getattr(args, name) is not None}
    if args.records:
        given["records"] = tuple(args.records)
    settings = dataclasses.replace(Settings.load(os.environ), **given)
    server.serve(settings, Path.cwd())
    return "stopped"


# --- Arguments ---------------------------------------------------------------------------------------------------


def _ids(text: str) -> list[str]:
    return [part.strip() for part in text.split(",") if part.strip()]


class _Commands:
    """Adds subcommands that all take --record, wherever it is written."""

    def __init__(self, parser: argparse.ArgumentParser, title: str):
        self.group = parser.add_subparsers(title=title, metavar="<command>", required=True)

    def add(self, name: str, help: str, **more: str) -> argparse.ArgumentParser:
        parser = self.group.add_parser(
            name,
            help=help,
            description=help[0].upper() + help[1:] + ".",
            formatter_class=argparse.RawDescriptionHelpFormatter,
            allow_abbrev=False,
            **more,
        )
        _add_record(parser)
        return parser

    def change(self, name: str, function: object, help: str, run: object = _change, **more: str):
        parser = self.add(name, help, **more)
        parser.set_defaults(run=run, change=function)
        return parser


def _add_record(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--record",
        metavar="PATH",
        default=argparse.SUPPRESS,
        help="the record or its folder (default: DELIVERY_RECORD, or the one in this folder or above)",
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="delivery",
        description="Track a delivery in one YAML record that can't contradict itself.",
        epilog=GUIDE,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    parser.add_argument("--version", action="version", version=f"delivery {version('delivery-pages')}")
    _add_record(parser)
    top = _Commands(parser, "commands")

    p = top.add("new", "create a record")
    p.add_argument("slug", help="short name, such as herb-garden")
    p.add_argument("--title", required=True)
    p.add_argument("--repo", help="repo name (default: from git)")
    p.add_argument("--dir", help="folder for the record (default: tmp/<slug> in the main checkout)")
    p.set_defaults(run=_new)

    p = top.add("show", "print a short summary")
    p.add_argument("--all", action="store_true", help="include finished phases, sessions, links and documents")
    p.add_argument("--markdown", action="store_true", help="a page for people, such as PROGRESS.md on GitHub")
    p.add_argument("--output", metavar="FILE", help="write the Markdown here instead of printing it")
    p.set_defaults(run=_show)

    top.add("check", "say whether the record is valid, and how to fix it if not").set_defaults(run=_check)

    p = top.group.add_parser(
        "serve", help="show every delivery on a web page", description=SERVE_HELP, allow_abbrev=False,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )  # fmt: skip
    p.add_argument("--records", action="append", metavar="PATTERN", help="where to look. May be given more than once")
    p.add_argument("--host", help="address to listen on (default: 127.0.0.1)")
    p.add_argument("--port", type=int, help="(default: 8642)")
    p.set_defaults(run=_serve)

    _phase_arguments(_Commands(top.add("phase", "add, edit or remove a phase"), "phase commands"))
    _step_arguments(
        _Commands(top.add("step", "add, edit or remove a step, set its status, or put it on hold"), "step commands")
    )

    p = top.change("stage", changes.stage, "record progress on a build step", epilog=STAGE_HELP)
    p.add_argument("name", metavar="step")
    p.add_argument("which", metavar="stage", choices=w.STAGES, help=", ".join(w.STAGES))
    p.add_argument("action", choices=("start", "done", "pass", "fail"), help="start, done, pass or fail")
    _add_run(p)
    p.add_argument("--outcome", help="what came of the step, in a sentence. With fail: what the check found")

    _ask_arguments(top)
    _doc_arguments(_Commands(top.add("doc", "publish, mark or remove a document"), "document commands"))

    pr = _Commands(top.add("pr", "add or remove a pull request"), "pull request commands")
    for name, function in (("add", changes.pr_add), ("remove", changes.pr_remove)):
        p = pr.change(name, function, f"{name} a pull request")
        p.add_argument("name", metavar="step")
        p.add_argument("url", help="the whole address")

    top.change("log", changes.log, "add an update for people to read").add_argument("text")
    top.change("finish", changes.finish, "mark the delivery finished, once nothing is left to do")
    top.change("reopen", changes.reopen, "carry on with a finished delivery")
    return parser


def _phase_arguments(phase: _Commands) -> None:
    add = phase.change("add", changes.phase_add, "add a phase")
    edit = phase.change("edit", changes.phase_edit, 'edit a phase. Give "" to clear a field', run=_edit)
    for p in (add, edit):
        p.add_argument("name", metavar="id")
        p.add_argument("--led-by", choices=(*w.LEADS, "") if p is edit else w.LEADS, help="who plans it")
        p.add_argument("--milestone", help="what is true when the phase is done")
    add.add_argument("title")
    add.add_argument("--before", metavar="PHASE", help="put it before this phase (default: last)")
    edit.add_argument("--title")
    phase.change("remove", changes.phase_remove, "remove an empty phase").add_argument("name", metavar="id")


def _step_arguments(step: _Commands) -> None:
    p = step.change("add", changes.step_add, "add a step")
    p.add_argument("name", metavar="id")
    p.add_argument("title")
    p.add_argument("--phase", required=True)
    p.add_argument("--kind", required=True, choices=w.STEP_KINDS)
    p.add_argument("--after", type=_ids, metavar="STEP,STEP", help="steps this one waits on")
    p.add_argument("--no-plan", dest="plan_stage", action="store_false", help="a build step without a Plan stage")
    p.add_argument("--external", metavar="REPO/DELIVERY", help="who owns an external step")

    p = step.change("edit", changes.step_edit, 'edit a step. Give "" to clear a field', run=_edit)
    p.add_argument("name", metavar="id")
    p.add_argument("--title")
    p.add_argument("--phase")
    p.add_argument("--after", type=_ids, metavar="STEP,STEP", help="replaces the whole list")
    p.add_argument("--external", metavar="REPO/DELIVERY")
    p.add_argument("--outcome", help="what came of it, in a sentence")

    p = step.change("status", changes.step_status, "set the status of a step that has no stages")
    p.add_argument("name", metavar="id")
    p.add_argument("status", choices=w.STATUSES, help=", ".join(w.STATUSES))
    p.add_argument("--by", metavar="TEXT", help="what a blocked step waits on")
    p.add_argument("--outcome", help="what came of it, in a sentence")
    _add_run(p)

    p = step.change("hold", changes.step_hold, "block, park or drop a build step. Its stages are kept")
    p.add_argument("name", metavar="id")
    p.add_argument("hold", choices=w.HOLDS, help=", ".join(w.HOLDS))
    p.add_argument("--by", metavar="TEXT", help="what a blocked step waits on")
    p = step.change("resume", changes.step_resume, "take a build step off hold")
    p.add_argument("name", metavar="id")

    p = step.change("remove", changes.step_remove, "remove a step")
    p.add_argument("name", metavar="id")
    p.add_argument("--all", dest="everything", action="store_true", help="and its asks and documents")


def _ask_arguments(top: _Commands) -> None:
    p = top.change("ask", changes.ask, "ask the owner something. Makes an owner step unless --step names one")
    p.add_argument("name", metavar="id")
    p.add_argument("text", help="the question, or what to try")
    p.add_argument("--recommend", help="your suggested answer")
    p.add_argument("--why", help="why you ask, or what depends on it")
    p.add_argument("--doc", metavar="ID", help="a document to read first")
    p.add_argument("--step", help="an owner step that exists")
    p.add_argument("--phase", help="for a new step (default: the only active phase)")
    p.add_argument("--title", help="for a new step (default: the question)")
    p.add_argument("--after", type=_ids, metavar="STEP,STEP", help="for a new step: what it waits on")
    p = top.change("answer", changes.answer, "record the owner's answer. The last answer finishes the step")
    p.add_argument("name", metavar="id")
    p.add_argument("text")
    top.change("withdraw", changes.withdraw, "close an ask that no longer matters").add_argument("name", metavar="id")


def _doc_arguments(doc: _Commands) -> None:
    p = doc.change("publish", None, "publish a document, or a new version of it", run=_publish)
    p.add_argument("path", help="a file in the record's folder or below")
    p.add_argument("--step", help="the step it belongs to (needed the first time)")
    p.add_argument("--kind", choices=w.DOC_KINDS, help="(needed the first time)")
    p.add_argument("--title", help="(default: its first Markdown heading)")
    p.add_argument("--id", dest="name", help="(default: from the file name)")
    p.add_argument("--state", choices=w.DOC_STATES, help="(default: draft)")
    p.add_argument("--for", choices=w.READERS, help="who should read it")
    p = doc.change("mark", changes.doc_mark, "say how far the latest version has got")
    p.add_argument("name", metavar="id")
    p.add_argument("state", choices=w.DOC_STATES)
    p = doc.change("remove", changes.doc_remove, "remove a document from the record, not from disk")
    p.add_argument("name", metavar="id")


def _add_run(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--agent", help="who is working, such as Opus")
    parser.add_argument("--session", help="that agent's own session id")
