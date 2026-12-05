import pytest

pytestmark = pytest.mark.gtk


def test_supported_versions_pass():
    from umbrielmod import __main__ as main

    assert main.version_problem(gtk=(4, 12, 0), adw=(1, 7, 0)) is None
    assert main.version_problem(gtk=(4, 20, 3), adw=(1, 9, 1)) is None


def test_old_gtk_is_reported():
    from umbrielmod import __main__ as main

    problem = main.version_problem(gtk=(4, 10, 4), adw=(1, 7, 2))
    assert "GTK 4.12 or newer" in problem and "GTK 4.10.4" in problem
    assert "libadwaita 1.7 or newer" not in problem


def test_old_libadwaita_is_reported():
    from umbrielmod import __main__ as main

    problem = main.version_problem(gtk=(4, 14, 0), adw=(1, 5, 0))
    assert "libadwaita 1.7 or newer" in problem and "libadwaita 1.5.0" in problem
    assert "GTK 4.12" not in problem


def test_runtime_versions_are_read():
    from umbrielmod import __main__ as main

    gtk, adw = main.runtime_versions()
    assert gtk[0] == 4 and adw[0] == 1


def test_version_problem_uses_the_saved_language(monkeypatch):
    """Without --lang the message is in the language chosen in the app, not English."""
    from umbrielmod import __main__ as main
    from umbrielmod import i18n, settings

    before = i18n.current_language()
    seen = {}

    class FakeApp:
        def __init__(self, config_path, problem):
            seen["problem"] = problem

        def run(self, argv):
            return 0

    monkeypatch.setattr(settings, "get", lambda key, default=None: "de" if key == "language" else default)
    monkeypatch.setattr(main, "runtime_versions", lambda: ((4, 10, 0), (1, 7, 0)))
    monkeypatch.setattr(main, "App", FakeApp)
    try:
        assert main.main([]) == 1
    finally:
        i18n.load(before)
    assert "braucht GTK 4.12 oder neuer" in seen["problem"], seen["problem"]
