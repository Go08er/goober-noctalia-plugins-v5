"""Presentation facts shared by the offline suite and the live comparator.

Two helper payloads are equivalent when these facts match: the presentation
state, the readiness text and visual fields, the Hydra link, the channel, and
every readiness, detail, gate, blocker, progress and revision line of the
tooltip. Text that carries no status, such as the click hint that the current
helper intentionally no longer prints, is not compared.
"""

from __future__ import annotations

PRESENTATION_FIELDS = ("text", "icon", "iconColor", "textColor", "url", "channel")
OBSOLETE_TOOLTIP_LINES = frozenset({"Left click refreshes. Right click opens Hydra."})


def presentation_projection(payload: dict[str, object]) -> dict[str, object]:
    projected: dict[str, object] = {key: payload.get(key) for key in PRESENTATION_FIELDS}
    projected["state"] = payload.get("presentationState", payload.get("state"))
    projected["tooltip"] = "\n".join(
        line
        for line in str(payload.get("tooltip", "")).splitlines()
        if line and line not in OBSOLETE_TOOLTIP_LINES
    )
    return projected


def presentation_diff(
    old: dict[str, object], new: dict[str, object]
) -> dict[str, dict[str, object]]:
    """Return the projected facts that differ, as {key: {old, new}}."""
    old_view = presentation_projection(old)
    new_view = presentation_projection(new)
    return {
        key: {"old": old_view.get(key), "new": new_view.get(key)}
        for key in sorted(set(old_view) | set(new_view))
        if old_view.get(key) != new_view.get(key)
    }
