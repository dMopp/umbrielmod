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
