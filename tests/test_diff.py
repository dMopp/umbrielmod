"""The changes shown before saving and before a backup is loaded (diffview), the
order of the questions when saving, the setting, and restoring a backup.

The dialog itself is checked on a private Broadway display (``diff_dialog`` in
tests/test_gtk_smoke.py)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from umbrielmod import config, diffview, umbriel
from umbrielmod.config import Config


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for var, name in (("XDG_CONFIG_HOME", "c"), ("XDG_STATE_HOME", "s"), ("XDG_CACHE_HOME", "x")):
        monkeypatch.setenv(var, str(tmp_path / name))
    monkeypatch.setattr(umbriel, "check", lambda path: umbriel.Validation())
    monkeypatch.setattr(config.shutil, "which", lambda name: None)


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def setup(tmp_path: Path, main: str = '[general]\nmod_key = "Super"\n\n[include]\nfiles = ["extra.toml"]\n',
          extra: str | None = "[layout]\ngap = 4\n") -> Config:
    p = write(tmp_path / "u" / "config.toml", main)
    if extra is not None:
        write(p.parent / "extra.toml", extra)
    return Config(p)


# ------------------------------------------------------------------ the diff


def test_nothing_changed_is_empty(tmp_path):
    cfg = setup(tmp_path)
    changes = diffview.pending(cfg)
    assert changes.empty and changes.files == [] and changes.broken == []
    assert diffview.diff_file("a", "x = 1\n", "x = 1\n") is None


def test_several_files_main_include_and_shader(tmp_path):
    cfg = setup(tmp_path)
    cfg.main.set(("general", "mod_key"), "Alt")
    cfg.files[1].set(("layout", "gap"), 8)
    cfg.files[1].set(("layout", "mode"), "dwindle")
    shader = write(cfg.dir / "shaders" / "glow.frag", "void main() {}\n")
    cfg.set_raw(shader, "void main() { /* glow */ }\n")
    changes = diffview.pending(cfg)
    assert [f.label for f in changes.files] == ["config.toml", "extra.toml", "shaders/glow.frag"]
    main, extra, frag = changes.files
    assert main.lines == ["@@ -1,5 +1,5 @@", " [general]", '-mod_key = "Super"', '+mod_key = "Alt"', " ",
                          " [include]", ' files = ["extra.toml"]']
    assert (main.added, main.removed, main.status, main.included_by) == (1, 1, "changed", "")
    assert extra.included_by == "config.toml" and (extra.added, extra.removed) == (2, 1)
    assert "+gap = 8" in extra.lines and "-gap = 4" in extra.lines
    assert frag.lines[1:] == ["-void main() {}", "+void main() { /* glow */ }"]
    assert (changes.added, changes.removed) == (4, 3)
    assert changes.summary() == "3 files: 4 lines added, 3 removed"
    assert extra.stat() == "+2 −1" and extra.stat_spoken() == "2 lines added, 1 removed"


def test_a_new_included_file(tmp_path):
    cfg = setup(tmp_path, extra=None)  # included, but not there yet
    tf = cfg.files[1]
    assert not tf.exists
    tf.set(("layout", "gap"), 6)
    changes = diffview.pending(cfg)
    (new,) = changes.files
    assert new.status == "new" and new.old is None and new.included_by == "config.toml"
    assert new.lines[0].startswith("@@ -0,0 +1,") and "+gap = 6" in new.lines
    assert all(line.startswith("+") for line in new.lines[1:]) and new.added == len(new.lines) - 1
    assert changes.summary() == f"1 file: {new.added} lines added, 0 removed (1 new file)"


def test_new_and_deleted_files_and_empty_ones():
    gone = diffview.diff_file("old.toml", "a = 1\n", None)
    assert gone.status == "deleted" and gone.lines == ["@@ -1 +0,0 @@", "-a = 1"]
    assert diffview.Changes([gone]).summary() == "1 file: 0 lines added, 1 removed (1 file deleted)"
    empty = diffview.diff_file("new.toml", None, "")
    assert empty.status == "new" and empty.lines == ["(empty file)"] and (empty.added, empty.removed) == (0, 0)


def test_unicode_and_line_separators_inside_strings(tmp_path):
    cfg = setup(tmp_path, main='[general]\nautostart = ["fünf zwei", "日本語"]\n', extra=None)
    cfg.main.set(("general", "autostart"), ["fünf zwei", "日本語 🚀"])
    (d,) = diffview.pending(cfg).files
    # U+2028 is no line break in TOML: one line removed, one added
    assert d.lines == ["@@ -1,2 +1,2 @@", " [general]", '-autostart = ["fünf zwei", "日本語"]',
                       '+autostart = ["fünf zwei", "日本語 🚀"]']
    assert (d.added, d.removed) == (1, 1)


def test_missing_newline_at_the_end_and_line_endings():
    d = diffview.diff_file("a.toml", "x = 1", "x = 2\n")
    assert d.lines == ["@@ -1 +1 @@", "-x = 1", diffview.NO_NEWLINE, "+x = 2"]
    assert (d.added, d.removed) == (1, 1)  # the marker line is no change of its own
    crlf = diffview.diff_file("a.toml", "x = 1\r\n", "x = 1\n")
    assert crlf.lines == ["@@ -1 +1 @@", "-x = 1␍", "+x = 1"]


def test_a_file_with_a_parse_error_is_listed_not_diffed(tmp_path):
    cfg = setup(tmp_path, extra="[layout\ngap = 4\n")
    cfg.main.set(("general", "mod_key"), "Alt")
    changes = diffview.pending(cfg)
    assert [f.label for f in changes.files] == ["config.toml"]
    ((label, error),) = changes.broken
    assert label == "extra.toml" and error
    # text typed in the raw editor to fix it is what saving would write
    typed = {cfg.files[1].real_path: "[layout]\ngap = 4\n"}
    fixed = diffview.pending(cfg, typed)
    assert [f.label for f in fixed.files] == ["config.toml", "extra.toml"] and fixed.broken == []
    assert fixed.files[1].lines == ["@@ -1,2 +1,2 @@", "-[layout", "+[layout]", " gap = 4"]


def test_against_what_is_on_disk_now(tmp_path):
    """Changed on disk meanwhile: the diff shows what writing really changes there."""
    cfg = setup(tmp_path, extra=None)
    cfg.main.set(("general", "mod_key"), "Alt")
    cfg.main.path.write_text('[general]\nmod_key = "Ctrl"\n\n[include]\nfiles = ["extra.toml"]\n')
    (d,) = diffview.pending(cfg).files
    assert '-mod_key = "Ctrl"' in d.lines and '+mod_key = "Alt"' in d.lines
    cfg.main.path.write_text(cfg.main.as_string())  # the disk holds it already: nothing to show
    assert diffview.pending(cfg).empty


def test_restore_compares_the_editor_state_with_the_backup(tmp_path):
    cfg = setup(tmp_path)
    cfg.main.set(("general", "mod_key"), "Alt")  # unsaved: the backup is compared with this
    backup = '[general]\nmod_key = "Super"\nxwayland = false\n\n[include]\nfiles = ["extra.toml"]\n'
    (d,) = diffview.restore(cfg, cfg.main, backup).files
    assert d.lines[1:4] == [" [general]", '-mod_key = "Alt"', '+mod_key = "Super"']
    assert "+xwayland = false" in d.lines
    assert diffview.restore(cfg, cfg.main, cfg.main.as_string()).empty
    (inc,) = diffview.restore(cfg, cfg.files[1], "[layout]\ngap = 2\n").files
    assert inc.included_by == "config.toml"


def test_save_stops_for_the_review_without_writing(tmp_path):
    cfg = setup(tmp_path)
    before = cfg.main.path.read_text()
    cfg.main.set(("general", "mod_key"), "Alt")
    result = cfg.save(review=True)
    assert not result.ok and result.reason == "review" and result.validation is not None
    assert cfg.main.path.read_text() == before and cfg.dirty
    assert not config.backup_dir().exists()  # no backup either
    assert cfg.save().ok and 'mod_key = "Alt"' in cfg.main.path.read_text()


def test_errors_come_before_the_review(tmp_path, monkeypatch):
    cfg = setup(tmp_path)
    cfg.main.set(("general", "mod_key"), "Alt")
    monkeypatch.setattr(umbriel, "check", lambda path: umbriel.Validation(
        [umbriel.Diagnostic("error", "bad mod_key", path, 2, 1)]))
    assert cfg.save(review=True).reason == "invalid"


# ------------------------------------------------------------------ saving: the questions and their order


def window(cfg: Config, review: bool = True):
    from test_data_loss import fake_main_window

    w = fake_main_window({}, "general", cfg)
    w.review = review
    return w


def headings(w) -> list[str]:
    return [a[0] for a in w.asked]


@pytest.mark.gtk
def test_review_is_the_last_question_before_writing(tmp_path, monkeypatch):
    """Conflict, then warnings, then the review, then the write and the override hint; each once."""
    from umbrielmod.window import MainWindow

    cfg = setup(tmp_path)
    p = cfg.main.path
    cfg.main.set(("layout", "gap"), 9)
    p.write_text(p.read_text() + "# from another tool\n")  # changed on disk: a conflict
    monkeypatch.setattr(umbriel, "check", lambda path: umbriel.Validation(
        [umbriel.Diagnostic("warning", "unknown key bogus", path, 1, 1)]))
    w = window(cfg)
    w.ctx.overrides = {("layout", "gap"): 12}
    outcome: list[bool] = []
    assert not MainWindow.save(w, outcome.append)
    assert headings(w) == ["Changed outside UmbrielMod"]
    w.asked[-1][2]("overwrite")
    assert headings(w) == ["Changed outside UmbrielMod", "Umbriel reports warnings"]
    w.asked[-1][2]("save")
    assert headings(w)[-1] == "Review changes" and outcome == []
    changes = w.asked[-1][3]
    assert "-# from another tool" in changes.files[0].lines  # overwriting it is part of what is shown
    assert "# from another tool" in p.read_text()  # nothing written before the answer
    w.asked[-1][2]("save")
    assert "gap = 9" in p.read_text() and "# from another tool" not in p.read_text()
    assert outcome == [True]
    assert headings(w) == ["Changed outside UmbrielMod", "Umbriel reports warnings", "Review changes",
                           "Temporary value still applies"]


@pytest.mark.gtk
def test_cancelling_the_review_writes_nothing(tmp_path):
    from umbrielmod.window import MainWindow

    cfg = setup(tmp_path)
    before = cfg.main.path.read_text()
    cfg.main.set(("general", "mod_key"), "Alt")
    w = window(cfg)
    outcome: list[bool] = []
    assert not MainWindow.save(w, outcome.append)
    w.asked[-1][2]("cancel")
    assert outcome == [False] and cfg.main.path.read_text() == before and cfg.dirty
    assert w.toasts == []  # no "Saved"


@pytest.mark.gtk
def test_setting_off_saves_without_the_review(tmp_path):
    from umbrielmod import diff_dialog, settings
    from umbrielmod.window import MainWindow

    assert diff_dialog.review_enabled()  # on by default
    settings.set(diff_dialog.SETTING, False)
    assert not diff_dialog.review_enabled() and not MainWindow._review_enabled()
    cfg = setup(tmp_path)
    cfg.main.set(("general", "mod_key"), "Alt")
    w = window(cfg)
    w._review_enabled = MainWindow._review_enabled  # the real setting
    assert MainWindow.save(w) and w.asked == []
    assert 'mod_key = "Alt"' in cfg.main.path.read_text()


@pytest.mark.gtk
def test_nothing_to_show_saves_without_the_review(tmp_path):
    from umbrielmod.window import MainWindow

    cfg = setup(tmp_path, extra=None)
    cfg.main.set(("general", "mod_key"), "Alt")
    cfg.main.path.write_text(cfg.main.as_string())  # someone wrote the same text: a conflict, no difference
    w = window(cfg)
    assert not MainWindow.save(w)
    w.asked[-1][2]("overwrite")
    assert headings(w) == ["Changed outside UmbrielMod"] and not cfg.dirty


@pytest.mark.gtk
def test_changed_on_disk_while_reviewing_asks_again(tmp_path):
    """The review showed outdated changes: after "Overwrite" it is shown once more."""
    from umbrielmod.window import MainWindow

    cfg = setup(tmp_path)
    cfg.main.set(("general", "mod_key"), "Alt")
    w = window(cfg)
    outcome: list[bool] = []
    MainWindow.save(w, outcome.append)
    p = cfg.main.path
    p.write_text(p.read_text() + "# meanwhile\n")
    w.asked[-1][2]("save")
    assert headings(w) == ["Review changes", "Changed outside UmbrielMod"]
    w.asked[-1][2]("overwrite")
    assert headings(w)[-1] == "Review changes" and "-# meanwhile" in w.asked[-1][3].files[0].lines
    w.asked[-1][2]("save")
    assert outcome == [True] and "# meanwhile" not in p.read_text()


@pytest.mark.gtk
def test_save_while_the_review_is_open_does_nothing(tmp_path):
    from umbrielmod.window import MainWindow

    cfg = setup(tmp_path)
    cfg.main.set(("general", "mod_key"), "Alt")
    w = window(cfg)
    w._review_dialog = object()  # Ctrl+S again while it is shown
    outcome: list[bool] = []
    assert not MainWindow.save(w, outcome.append)
    assert outcome == [False] and w.asked == [] and cfg.dirty


# ------------------------------------------------------------------ restoring a backup


def backups_page(cfg: Config):
    from umbrielmod.pages.raw import BackupsPage

    page = SimpleNamespace(ctx=SimpleNamespace(cfg=cfg, toasts=[], changed=lambda: None), restored=[], confirms=[])
    page.ctx.toast = page.ctx.toasts.append
    page.on_restored = lambda: page.restored.append(True)
    page._confirm = lambda changes, body, on_restore: page.confirms.append((changes, body, on_restore))
    page._load = lambda tf, text: BackupsPage._load(page, tf, text)
    return page


@pytest.mark.gtk
def test_restore_cancelled_changes_nothing(tmp_path):
    from umbrielmod.pages.raw import BackupsPage

    cfg = setup(tmp_path)
    before = cfg.main.as_string()
    backup = write(tmp_path / "b" / "config.toml.bak", before.replace("Super", "Alt"))
    page = backups_page(cfg)
    BackupsPage.restore(page, backup, cfg.main.path)
    ((changes, body, _restore),) = page.confirms
    assert changes.files[0].lines[2:4] == ['-mod_key = "Super"', '+mod_key = "Alt"']
    assert "Nothing is written until you save" in body
    # Cancel: the callback is never called
    assert cfg.main.as_string() == before and not cfg.dirty and cfg.undo_stack == [] and page.ctx.toasts == []


@pytest.mark.gtk
def test_restore_confirmed_loads_the_backup(tmp_path):
    from umbrielmod.pages.raw import BackupsPage

    cfg = setup(tmp_path)
    text = cfg.main.as_string().replace("Super", "Alt")
    backup = write(tmp_path / "b" / "config.toml.bak", text)
    page = backups_page(cfg)
    BackupsPage.restore(page, backup, cfg.main.path)
    page.confirms[0][2]()  # "Restore"
    assert cfg.main.as_string() == text and cfg.dirty and len(cfg.undo_stack) == 1
    assert page.ctx.toasts == ["Backup loaded – press “Save” to keep it"]
    assert 'mod_key = "Super"' in cfg.main.path.read_text()  # not saved


@pytest.mark.gtk
def test_restore_of_an_identical_backup_asks_nothing(tmp_path):
    from umbrielmod.pages.raw import BackupsPage

    cfg = setup(tmp_path)
    backup = write(tmp_path / "b" / "config.toml.bak", cfg.main.as_string())
    page = backups_page(cfg)
    BackupsPage.restore(page, backup, cfg.main.path)
    assert page.confirms == [] and page.ctx.toasts == ["This backup matches the current state – nothing to restore"]
