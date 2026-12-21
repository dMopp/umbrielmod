"""``[environment]``: variables Umbriel exports when it starts (no GTK here).

Umbriel reads them only at startup (restart.py lists ``environment.<name>``),
and every value is a string.
"""

from __future__ import annotations

import re

SECTION = "environment"
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def valid_name(name: str) -> bool:
    """A name a shell and ``setenv`` accept: letters, digits and _, not starting with a digit."""
    return bool(_NAME.match(name))


def is_environment(path: tuple) -> bool:
    """``path`` is the ``[environment]`` table itself."""
    return tuple(path) == (SECTION,)
