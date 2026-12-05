"""Rules made from an open window or layer: their ``match`` tables (no GTK)."""

from __future__ import annotations

from . import umbriel
from .i18n import _

# What a rule made from an open window matches (keys of window_rule[].match).
BY_APP_ID, BY_TITLE, BY_BOTH = "app_id", "title", "both"


def exact_regex(text: str) -> str:
    """A regex that matches exactly ``text`` (Umbriel matches app IDs, titles and namespaces by regex)."""
    special = set(".^$*+?()[]{}|\\")
    return "^" + "".join(f"\\{c}" if c in special else c for c in text) + "$"


def window_match_choices(win: dict) -> list[str]:
    """The ways a rule can match ``win``: only by properties it has."""
    app_id, title = bool(win.get("app_id")), bool(win.get("title"))
    return [by for by, ok in ((BY_APP_ID, app_id), (BY_TITLE, title), (BY_BOTH, app_id and title)) if ok]


def window_match(win: dict, by: str) -> dict:
    """The ``match`` table of a rule for the open window ``win``, matching by ``by``."""
    match = {}
    if by in (BY_APP_ID, BY_BOTH) and win.get("app_id"):
        match["app_id"] = exact_regex(win["app_id"])
    if by in (BY_TITLE, BY_BOTH) and win.get("title"):
        match["title"] = exact_regex(win["title"])
    return match


def window_toast(win: dict, by: str) -> str:
    """The toast after a rule for ``win`` was created."""
    app_id, title = win.get("app_id", ""), win.get("title", "")
    if by == BY_TITLE:
        return _("Rule for window title “{title}” created").format(title=title)
    if by == BY_BOTH:
        return _("Rule for {app} with title “{title}” created").format(app=app_id, title=title)
    return _("Rule for {app} created").format(app=app_id) + (f" ({title})" if title else "")


def layer_rule(namespace: str) -> dict:
    """A layer rule for the layer surfaces named ``namespace``.

    Umbriel matches layers by namespace, layer and start-up time; the namespace
    is what names a bar, dock or launcher (its docs: run `umbriel layers`)."""
    return {"match": {"namespace": exact_regex(namespace)}}


def layer_items(layers: list[umbriel.Layer]) -> list[tuple[str, str]]:
    """(namespace, "<layer> layer on <outputs>") per namespace; a bar on two outputs is one entry."""
    seen: dict[str, tuple[list[str], list[str]]] = {}
    for layer in layers:
        kinds, outputs = seen.setdefault(layer.namespace, ([], []))
        if layer.layer and layer.layer not in kinds:
            kinds.append(layer.layer)
        if layer.output and layer.output not in outputs:
            outputs.append(layer.output)
    items = []
    for namespace, (kinds, outputs) in seen.items():
        kind, where = ", ".join(kinds) or "?", ", ".join(outputs)
        items.append((namespace, _("{layer} layer on {outputs}").format(layer=kind, outputs=where) if where
                      else _("{layer} layer").format(layer=kind)))
    return items
