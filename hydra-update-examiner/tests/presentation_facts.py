"""Presentation facts shared by the offline suite and the live comparator.

Two helper payloads are equivalent when these facts match: the presentation
state, the readiness text and visual fields, the Hydra link, the channel, and
every readiness, detail, gate, blocker, progress and revision fact.

The current helper reports facts and stable keys, and the service translates
them. The pre-refactor baseline printed an English tooltip instead; its lines
are parsed into the same facts here. Text that carries no status, such as the
baseline's click hint, is not compared.
"""

from __future__ import annotations

import re

VISUAL_FIELDS = ("text", "icon", "iconColor", "textColor", "url", "channel")
FACT_KEYS = (
    "readiness",
    "launched",
    "detail",
    "project",
    "jobset",
    "evalId",
    "gateLabel",
    "gateStatus",
    "gateBuild",
    "gateFailed",
    "gatePending",
    "gateTotal",
    "progressPercent",
    "pending",
    "total",
    "failed",
    "evalRevision",
    "channelRevision",
)
GATE_FACTS = ("gateStatus", "gateBuild", "gateFailed", "gatePending", "gateTotal")

# Gate labels printed by the baseline, mapped to the keys the helper reports.
GATE_STATUS_KEYS = {
    "Running": "running",
    "Queued": "queued",
    "Succeeded": "succeeded",
    "Failed": "failed",
    "Dependency failed": "dependency_failed",
    "Aborted": "aborted",
    "Cancelled": "canceled",
    "Canceled": "canceled",
    "Failed with output": "failed_with_output",
    "Timed out": "timed_out",
    "Log size limit exceeded": "log_limit_exceeded",
    "Output size limit exceeded": "output_limit_exceeded",
    "not used": "not_used",
}
DETAIL_PATTERNS = (
    ("launched", r"launched: latest visible eval is published; update now"),
    ("blocked_constituents", r"blocked: \S+ gate has \d+ failed blocker constituents"),
    ("blocked_status_failures", r"blocked: \S+ gate is .+; blocker failures present"),
    ("blocked_status", r"blocked: \S+ gate is .+"),
    ("imminent", r"imminent: channel gate passed; waiting for channel publication"),
    ("close_draining", r"close: channel gate passed; candidate eval queue still draining"),
    ("waiting_gate", r"waiting for \S+ gate: .+"),
    ("gate_unresolved", r"\S+ gate unresolved: .+"),
    ("waiting_eval", r"waiting for eval completion"),
)


def _number(value: str | None) -> int | None:
    return None if value in (None, "", "unknown") else int(value)


def _text(value: str | None) -> str | None:
    return None if value in (None, "", "unknown") else value


def tooltip_facts(tooltip: str) -> dict[str, object]:
    """Parse the baseline helper's English tooltip into helper facts."""
    lines = [line for line in tooltip.splitlines() if line]
    facts: dict[str, object] = {}
    if lines and (match := re.fullmatch(r".+: (?:(\d+)%|(Launched))", lines[0])):
        facts["launched"] = match.group(2) is not None
        facts["readiness"] = _number(match.group(1))
    if len(lines) > 1:
        for key, pattern in DETAIL_PATTERNS:
            if re.fullmatch(pattern, lines[1]):
                facts["detail"] = key
                break
    patterns = {
        r"Hydra eval: ([^:]+):(\S+) #(\d+)": ("project", "jobset", "evalId"),
        r"Gate \(([^)]*)\): (.+), build (\S+)": ("gateLabel", "gateStatus", "gateBuild"),
        r"Gate blockers: (\S+) failed, (\S+) pending / (\S+)": (
            "gateFailed",
            "gatePending",
            "gateTotal",
        ),
        r"Candidate progress: ([0-9.]+)%": ("progressPercent",),
        r"Pending jobs: (\d+) / (\d+)": ("pending", "total"),
        r"Failed/aborted: (\d+)": ("failed",),
        r"Eval revision: (\S+)": ("evalRevision",),
        r"Channel revision: (\S+) \((?:known|unavailable)\)": ("channelRevision",),
    }
    for line in lines[2:]:
        for pattern, keys in patterns.items():
            match = re.fullmatch(pattern, line)
            if match is None:
                continue
            for key, value in zip(keys, match.groups()):
                if key == "gateStatus":
                    facts[key] = GATE_STATUS_KEYS.get(value, "unknown")
                elif key in ("project", "jobset", "gateLabel", "progressPercent",
                             "evalRevision", "channelRevision"):
                    facts[key] = _text(value)
                else:
                    facts[key] = _number(value)
    return facts


def payload_facts(payload: dict[str, object]) -> dict[str, object]:
    facts = payload.get("facts")
    if not isinstance(facts, dict):
        facts = tooltip_facts(str(payload.get("tooltip", "")))
    return {key: facts.get(key) for key in FACT_KEYS}


def presentation_projection(payload: dict[str, object]) -> dict[str, object]:
    projected: dict[str, object] = {key: payload.get(key) for key in VISUAL_FIELDS}
    projected["state"] = payload.get("presentationState", payload.get("state"))
    projected.update(payload_facts(payload))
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
