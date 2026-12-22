"""Copies of published documents, and what may be read from a delivery's folder. Nothing here needs the page."""

import os
import re
import subprocess
import time
from html import unescape
from urllib.parse import unquote

import pytest

from delivery_pages import files, store, versions

FIRST = ("--step", "layout", "--kind", "plan")


@pytest.fixture
def folder(record):
    return record.parent


def write(folder, path, content="x"):
    file = folder / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(content if isinstance(content, bytes) else content.encode())
    return file


def test_every_version_is_kept_with_its_pictures(folder, record, delivery):
    write(folder, "plans/beds.md", "# Beds\n\n![Beds](../shots/a.png)\n")
    write(folder, "shots/a.png", "first")
    delivery.ok("doc", "publish", "plans/beds.md", *FIRST)
    write(folder, "plans/beds.md", "# Beds, again\n\n![Beds](../shots/a.png)\n")
    delivery.ok("doc", "publish", "plans/beds.md")
    (folder / "shots/a.png").unlink()

    one, two = (versions.copy_of(folder, "beds", n) for n in (1, 2))
    assert (one.folder / one.path).read_text().startswith("# Beds\n")
    assert (two.folder / two.path).read_text().startswith("# Beds, again")
    assert (one.folder / "shots/a.png").read_text() == "first"
    assert (one.folder / "shots/a.png").stat().st_ino == (two.folder / "shots/a.png").stat().st_ino
    assert versions.kept(folder, "beds", 2) == [1, 2]
    assert one.published == store.read(record).docs[0].published


def test_a_change_to_only_a_picture_is_a_new_version(folder, record, delivery):
    write(folder, "beds.md", '![Beds](a.png)\n\n<img src="b&amp;c.png">\n')
    write(folder, "a.png", "first")
    write(folder, "b&c.png", "first")
    assert delivery.ok("doc", "publish", "beds.md", *FIRST) == "doc beds published, version 1"
    assert "unchanged" in delivery.ok("doc", "publish", "beds.md")
    delivery.ok("doc", "mark", "beds", "approved")
    for version, picture in ((2, "a.png"), (3, "b&c.png")):
        write(folder, picture, "second")
        said = f"doc beds published, version {version}. Version 1 was approved"
        assert delivery.ok("doc", "publish", "beds.md") == said
        assert "unchanged" in delivery.ok("doc", "publish", "beds.md")
    assert (store.read(record).docs[0].state, store.read(record).docs[0].approved) == ("draft", 1)


def test_a_picture_that_comes_later_is_a_change(folder, delivery):
    write(folder, "beds.md", "![Beds](a.png)")
    said = delivery.ok("doc", "publish", "beds.md", *FIRST)
    assert said == "doc beds published, version 1. Couldn't include a.png: missing, too large or outside the folder"
    write(folder, "a.png")
    assert delivery.ok("doc", "publish", "beds.md") == "doc beds published, version 2"


def test_a_document_moved_with_its_pictures_is_the_same(folder, record, delivery):
    write(folder, "one/beds.md", "![Beds](a.png)")
    write(folder, "one/a.png")
    delivery.ok("doc", "publish", "one/beds.md", *FIRST)
    (folder / "one").rename(folder / "two")
    assert "still version 1" in delivery.ok("doc", "publish", "two/beds.md", "--id", "beds")
    assert store.read(record).docs[0].path == "two/beds.md"


def test_a_document_published_before_copies_were_kept(folder, delivery):
    write(folder, "beds.md")
    delivery.ok("doc", "publish", "beds.md", *FIRST)
    subprocess.run(["rm", "-r", str(folder / files.VERSIONS)], check=True)
    assert versions.copy_of(folder, "beds", 1) is None
    assert "still version 1" in delivery.ok("doc", "publish", "beds.md")
    assert versions.copy_of(folder, "beds", 1)


def test_a_mock_up_is_kept_with_all_its_parts(folder, delivery):
    write(folder, "mock/page.html", "<link rel=stylesheet href='look.css'><script src=act.js></script>")
    write(folder, "mock/look.css", "body { background: url(back.png) }")
    write(folder, "mock/act.js")
    write(folder, "mock/back.png")
    delivery.ok("doc", "publish", "mock/page.html", "--step", "layout", "--kind", "mock-up")
    copy = versions.copy_of(folder, "page", 1)
    assert {p.name for p in copy.folder.rglob("*.*")} == {"page.html", "look.css", "act.js", "back.png"}


def test_a_refused_version_leaves_the_record_and_is_replaced(folder, record, delivery):
    write(folder, "beds.md", "one")
    before = record.read_text()
    assert "no step called nowhere" in delivery.refused(
        "doc", "publish", "beds.md", "--step", "nowhere", "--kind", "plan"
    )
    assert not (folder / files.VERSIONS).exists()
    write(folder, f"{files.VERSIONS}/beds/1/about.json", "{}")  # Left by a command killed before it wrote the record.
    write(folder, f"{files.VERSIONS}/beds/.new-x/about.json", "{}")
    assert record.read_text() == before
    delivery.ok("doc", "publish", "beds.md", *FIRST)
    copy = versions.copy_of(folder, "beds", 1)
    assert (copy.folder / copy.path).read_text() == "one"
    assert os.listdir(folder / files.VERSIONS / "beds") == ["1"]


def test_another_document_with_the_id_of_a_removed_one(folder, delivery):
    write(folder, "plan.md", "one")
    delivery.ok("doc", "publish", "plan.md", *FIRST)
    write(folder, "plan.md", "two")
    delivery.ok("doc", "publish", "plan.md")
    for number in (1, 2):
        delivery.ok("doc", "remove", "plan")
        write(folder, "plan.md", f"again {number}")
        said = delivery.ok("doc", "publish", "plan.md", *FIRST)
        assert said.startswith("doc plan published, version 1")
        assert said.endswith(f"an earlier document with this id are in {files.VERSIONS}/plan.{number}")
        copy = versions.copy_of(folder, "plan", 1)
        assert (copy.folder / copy.path).read_text() == f"again {number}"
        assert versions.kept(folder, "plan", 9) == [1]
    earlier = folder / files.VERSIONS / "plan.1"
    assert [(earlier / n / "files/plan.md").read_text() for n in ("1", "2")] == ["one", "two"]


def test_without_room_for_the_copy_nothing_is_published(folder, record, delivery):
    write(folder, "beds.md", "one")
    before = record.read_text()
    write(folder, files.VERSIONS, "a file in the way")
    assert "can't write in" in delivery.refused("doc", "publish", "beds.md", *FIRST)
    assert record.read_text() == before


@pytest.mark.parametrize("name", [".env", ".hidden/a.md", "secrets.yaml", "my-credentials.json", "secrets/db.yaml"])
def test_what_looks_secret_is_not_published(folder, delivery, name):
    write(folder, name)
    assert "so it can't be a document" in delivery.refused("doc", "publish", name, *FIRST)


@pytest.mark.parametrize("name", ["src/a.md", "clone/docs/a.md", "way/docs/a.md"])
def test_what_lies_in_code_is_not_published(folder, delivery, name):
    write(folder, "src/a.md")
    write(folder, "clone/docs/a.md")
    write(folder, "clone/.git/HEAD")
    (folder / "way").symlink_to("clone")
    assert "is in a clone or a folder of code" in delivery.refused("doc", "publish", name, *FIRST)
    assert not (folder / files.VERSIONS).exists()


def test_a_picture_swapped_for_a_link_while_it_is_copied(folder, delivery, tmp_path, monkeypatch):
    write(folder, "beds.md", "![Beds](a.png)")
    write(folder, "a.png")
    outside = write(tmp_path, "outside.png", "hush")
    right, looks = files.opened, []

    def opened(real):
        if real.name == "a.png":
            looks.append(real)
            if len(looks) == 2:  # First its size, then its content.
                real.unlink()
                real.symlink_to(outside)
        return right(real)

    monkeypatch.setattr(files, "opened", opened)
    delivery.refused("doc", "publish", "beds.md", *FIRST)
    assert len(looks) == 2
    assert not [p for p in (folder / files.VERSIONS).rglob("*.png") if p.read_text() == "hush"]


# --- What a document uses ------------------------------------------------------------------------------------------


def test_the_pictures_in_markdown():
    text = """
![one](one.png) ![two *big*](<two two.png> "Title") [![three](three.png)](x.md) ![four](a(1).png)
![five][ref] <img alt="a > b" src='six.svg'> ![no](https://a.example/no.png) ![up](../../no.png) ![q](q.png?x=1#y)
![%20](with%20space.png) `![no](no.png)` ![text](notes.md)

[ref]: five.jpg "Title"

```md
![no](no.png)
```
"""
    names = ["a(1).png", "five.jpg", "one.png", "q.png", "six.svg", "three.png", "two two.png", "with space.png"]
    assert files.uses(text, "plans/a.md") == [f"plans/{name}" for name in names]


@pytest.mark.parametrize(
    "text",
    [
        r"![a](my\_shot.png)",
        r"![a\]b](x.png)",
        r"![a [b\] c] d](x.png)",
        r"![a](x\(1.png) ![b](<y \> z.png>)",
        "> A quote ![with a long\n> description](x.png) in it",
        "> > ![a](\n> > x.png)",
        "> ```\n> ![no](no.png)\n> ```\n> ![a](x.png)",
        "- one\n\n  > ![a][b]\n\n[b]: x.png",
        "![a][b]\n\n[b]:\n  x.png",
        "![a][b\\]c]\n\n[b\\]c]: my\\_shot.png",
        "![a](x&amp;y.png) ![b](x%26y.png)",
        "![a](\\\\x.png)",
        "![a\nb](x.png 'With\na title')",
        "[![a](x.png)](y.md)",
    ],
)
def test_the_pictures_that_are_shown_are_those_that_are_kept(text):
    """Whatever the page makes of a text, the plain command must find the same without its parser."""
    render = pytest.importorskip("delivery_pages.page.render", reason="needs `uv sync --extra page`")
    html = render.markdown(text, "a.md", "", "pictures/")["html"]
    shown = {unquote(unescape(address)) for address in re.findall(r'<img src="pictures/([^"]*)"', html)}
    assert set(files.uses(text, "a.md")) == shown


@pytest.mark.parametrize(
    ("address", "leads_to"),
    [
        ("b.md", ("plans/b.md", "")),
        ("./b.md#part", ("plans/b.md", "#part")),
        ("../b%20c.md?x", ("b c.md", "")),
        ("..", (".", "")),
        ("../../b.md", None),
        ("%2e%2e/%2e%2e/b.md", None),
        ("/etc/passwd", None),
        ("//a.example/b.md", None),
        ("https://a.example/", None),
        ("file:///etc/passwd", None),
        ("..\\..\\b.md", None),
        ("a%00b.md", None),
        ("#part", None),
        ("", None),
    ],
)
def test_where_a_link_leads(address, leads_to):
    assert files.target(address, "plans") == leads_to


@pytest.mark.parametrize(
    ("before", "again", "after"),
    [
        ("", "[\n", ""),  # Definitions that never end.
        ("", "[a\n", "]"),
        ("[a]:", " ", "\n\n"),
        ("", "<img ", ""),
        ("", "<IMG a='<img \"", ""),
        ("", "<script a", ""),
        ("a", "`", "b" * 50_000),
        ("", "![", ""),
        ("", "![[a]", ""),
        ("", "url('", ""),
        ("", "src= ", ""),
        ("", "> ", ""),
        ("", "```\n~~~\n", ""),
    ],
)
@pytest.mark.parametrize("name", ["a.md", "a.html"])
def test_an_awkward_text_takes_no_time(before, again, after, name):
    """Of 100 KB. This is read by the page's server, where one slow text would stop everything."""
    text = before + again * ((100_000 - len(after)) // len(again)) + after
    start = time.process_time()
    files.uses(text, name)
    assert time.process_time() - start < 1


def test_parts_beside_brackets_and_code_that_never_end():
    text = "[open\n[a]:  \n  one.png\n[b\nc]: <two.png>\n\n<img <img src=three.png> \\``a ![](no.png)` ![](four.png)"
    assert files.uses(text, "a.md") == ["four.png", "one.png", "three.png", "two.png"]


# --- What may be read ----------------------------------------------------------------------------------------------


def test_only_notes_and_pictures_in_the_folder_are_open(tmp_path):
    root = tmp_path / "herb-garden"
    outside = write(tmp_path, "outside/secret.md")
    good = ["a.md", "design-tokens.md", "empty/x.png", "logs/run.log", "page.html", "secrets/how.md", "sub/deep/b.txt"]
    bad = [
        ".env", ".hidden.md", ".versions/a/1/files/a.md", "prod.env", "env.txt", "secrets.yaml", "db_password.txt",
        "api-keys.json", "id_rsa", "key.pem", "run.py", "clone/README.md", "clone/docs/x.md", "tree/README.md",
        "src/a.md", "node_modules/p/README.md", "venv2/a.md", "secrets/db.yaml", "sub/aws credentials/prod/one.json",
    ]  # fmt: skip
    for path in good + bad:
        write(root, path)
    write(root, "delivery.yaml")
    write(root, "clone/.git/HEAD")
    write(root, "tree/.git", "gitdir: elsewhere")
    write(root, "venv2/pyvenv.cfg")
    (root / "empty/.git").mkdir()  # Neither a clone nor a worktree.
    (root / "out.md").symlink_to(outside)
    (root / "out").symlink_to(outside.parent)
    (root / "round.md").symlink_to("round.md")
    (root / "near.md").symlink_to("a.md")
    (root / "hidden.md").symlink_to(".hidden.md")
    (root / "code.md").symlink_to("clone/README.md")
    (root / "way").symlink_to("clone")
    os.mkfifo(root / "pipe.md")

    assert files.listing(root) == sorted([*good, "near.md"], key=lambda p: ("/" in p, p))
    for path in [*good, "near.md", "sub"]:
        assert files.open_to_readers(root, path), path
    links = ["out.md", "out/secret.md", "round.md", "hidden.md", "code.md", "way/README.md", "way", "clone", "pipe.md"]
    climbing = ["../outside/secret.md", "sub/../../outside/secret.md", "gone.md", "a\0.md", "x" * 5000 + ".md"]
    for path in [*bad, *links, *climbing]:
        assert files.open_to_readers(root, path) is None, path


def test_a_delivery_kept_in_a_checkout_of_its_own_opens_nothing(tmp_path):
    write(tmp_path, "README.md")
    write(tmp_path, ".git/HEAD")
    assert files.listing(tmp_path) == []
    assert files.open_to_readers(tmp_path, "README.md") is None
