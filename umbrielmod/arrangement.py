"""Moving outputs in the arrangement with the keyboard (no GTK here, see pages/outputs.py).

Positions are logical pixels; ``rects`` maps an output name to ``[x, y, width, height]``.
"""

from __future__ import annotations

STEP = 10  # logical pixels per arrow key press
BIG_STEP = 100  # with Shift

ARROWS = {"Left": (-1, 0), "Right": (1, 0), "Up": (0, -1), "Down": (0, 1)}


def arrow_delta(key: str, shift: bool) -> tuple[int, int] | None:
    """How far an arrow key moves the selected output; None for any other key."""
    if key.startswith("KP_"):
        key = key[3:]
    direction = ARROWS.get(key)
    if direction is None:
        return None
    step = BIG_STEP if shift else STEP
    return direction[0] * step, direction[1] * step


def nudge(rects: dict[str, list[float]], name: str, dx: float, dy: float) -> None:
    """Move output ``name`` by ``dx``, ``dy`` (no snapping: the keyboard is exact)."""
    r = rects[name]
    r[0] += dx
    r[1] += dy


def normalize(rects: dict[str, list[float]]) -> dict[str, tuple[int, int]]:
    """Shift all outputs so the top-left one sits at 0,0; returns the rounded positions."""
    if not rects:
        return {}
    x0 = min(r[0] for r in rects.values())
    y0 = min(r[1] for r in rects.values())
    for r in rects.values():
        r[0], r[1] = r[0] - x0, r[1] - y0
    return {k: (round(v[0]), round(v[1])) for k, v in rects.items()}


def step_selection(names: list[str], current: str | None, forward: bool) -> str | None:
    """The output Tab (``forward``) or Shift+Tab selects next; None when the focus leaves the arrangement.

    Without a selection Tab starts at the first output and Shift+Tab at the last."""
    if not names:
        return None
    if current not in names:
        return names[0] if forward else names[-1]
    i = names.index(current) + (1 if forward else -1)
    return names[i] if 0 <= i < len(names) else None
