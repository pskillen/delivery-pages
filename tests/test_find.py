"""Which record a command uses, and where a new one goes."""

import subprocess

import pytest

from delivery_pages import store


def test_the_record_is_found_from_folders_below_it(record, delivery, monkeypatch):
    (record.parent / "plans").mkdir()
    monkeypatch.chdir(record.parent / "plans")
    assert str(record) in delivery.ok("check")


def test_the_option_beats_the_variable_and_the_variable_beats_the_folder(record, repo, delivery, monkeypatch):
    delivery.ok("new", "pond", "--title", "Dig a pond")
    delivery.ok("new", "shed", "--title", "Build a shed")
    monkeypatch.setenv("DELIVERY_RECORD", str(repo / "tmp/pond"))
    assert "tmp/pond" in delivery.ok("check")
    shed = repo / "tmp/shed/delivery.yaml"
    assert "tmp/shed" in delivery.ok("check", "--record", shed)
    assert "tmp/shed" in delivery.ok("--record", shed, "check")
    assert "there is no record at" in delivery.refused("check", "--record", repo / "tmp/fence")


def test_two_records_above_are_never_guessed_between(record, delivery, monkeypatch):
    inner = record.parent / "inner"
    inner.mkdir()
    (inner / "delivery.yaml").write_text(record.read_text())
    monkeypatch.chdir(inner)
    before = record.read_bytes()
    said = delivery.refused("log", "Hello")
    assert "more than one record" in said
    assert str(record) in said
    assert record.read_bytes() == before


def test_records_below_are_listed_but_not_used(record, repo, delivery, monkeypatch):
    monkeypatch.chdir(repo)
    assert str(record) in delivery.refused("check")


def test_no_record_anywhere(repo, delivery):
    assert "there is no delivery.yaml" in delivery.refused("show")


def test_new_goes_to_the_main_checkout_even_from_a_worktree(repo, delivery, monkeypatch):
    git = ["git", "-c", "user.name=A", "-c", "user.email=a@example.invalid"]
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "Start"], check=True)
    subprocess.run([*git, "remote", "add", "origin", "https://github.com/example/kitchen-garden.git"], check=True)
    subprocess.run([*git, "worktree", "add", "-q", "../side", "-b", "side"], check=True)
    monkeypatch.chdir(repo.parent / "side")
    delivery.ok("new", "pond", "--title", "Dig a pond")
    assert store.read(repo / "tmp/pond/delivery.yaml").repo == "kitchen-garden"


def test_new_never_replaces_or_nests(record, repo, delivery, monkeypatch):
    monkeypatch.chdir(repo)
    before = record.read_bytes()
    assert "already covers" in delivery.refused("new", "herb-garden", "--title", "Again")
    assert "already covers" in delivery.refused("new", "x", "--title", "X", "--dir", record.parent / "deep")
    assert record.read_bytes() == before
    assert not (record.parent / "deep").exists()


def test_a_refused_new_leaves_no_record(repo, delivery):
    assert "can't be 'Pond!'" in delivery.refused("new", "Pond!", "--title", "Dig a pond")
    assert not list(repo.glob("tmp/*/delivery.yaml"))


@pytest.mark.parametrize("how", ["file", "variable"])
def test_the_folder_is_a_setting(repo, delivery, monkeypatch, tmp_path, how):
    if how == "file":
        (tmp_path / "settings/delivery").mkdir(parents=True)
        (tmp_path / "settings/delivery/config.toml").write_text('folder = "notes"\n')
    else:
        monkeypatch.setenv("DELIVERY_FOLDER", "notes")
    delivery.ok("new", "pond", "--title", "Dig a pond")
    assert (repo / "notes/pond/delivery.yaml").exists()


@pytest.mark.parametrize("text", ["colour = 1", "folder = 3", "folder ="])
def test_bad_settings_are_reported(repo, delivery, monkeypatch, tmp_path, text):
    (tmp_path / "bad.toml").write_text(text)
    monkeypatch.setenv("DELIVERY_CONFIG", str(tmp_path / "bad.toml"))
    assert "bad.toml" in delivery.refused("new", "pond", "--title", "Dig a pond")
