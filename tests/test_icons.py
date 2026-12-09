"""The symbolic icons the sidebar falls back to without Noctalia's Tabler font.

Each one has to be in the Adwaita icon theme, and no two pages may share one.
Skipped where no Adwaita icon theme is installed (the Nix build sandbox).
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from umbrielmod.theme import FALLBACK_ICONS


def _adwaita() -> Path | None:
    dirs = [d for d in os.environ.get("XDG_DATA_DIRS", "").split(":") if d]
    for d in [*dirs, "/usr/share", "/usr/local/share", "/run/current-system/sw/share"]:
        theme = Path(d) / "icons" / "Adwaita" / "symbolic"
        if theme.is_dir():
            return theme
    return None


def test_every_fallback_icon_is_in_adwaita():
    theme = _adwaita()
    if theme is None:
        pytest.skip("no Adwaita icon theme installed")
    names = {p.stem for p in theme.rglob("*-symbolic.svg")}
    assert not [icon for icon in FALLBACK_ICONS.values() if icon not in names]


def test_each_page_has_its_own_icon():
    from umbrielmod.window import PAGES

    tabler = [icon for _pid, _title, icon, _spec, _doc in PAGES]
    assert len(set(tabler)) == len(tabler)
    fallback = [FALLBACK_ICONS[icon] for icon in tabler]
    assert len(set(fallback)) == len(fallback), fallback
