"""Runtime-status fixtures shared by the mock-host tests and the VM preview.

Each fixture says how a fake `wall-in-one ctl status` answers: a status-v2
snapshot on exit 0, exit 3 when nothing is listening, or exit 75 while the
runtime is busy. `@MEDIA@` stands for the directory holding the pictures;
the VM preview generates them, and the mock host substitutes a fake path.

When nothing is listening, `unit` is what `systemctl --user show
wall-in-one.service` reports, `start` is what `systemctl --user start` does,
and `lock` names an app lock some process holds (see lib/keepalive.luau).
`settle` is the keep-alive state to capture, after `starts` start attempts.
The fake systemctl in the VM and the mock host both read these; neither
ever reaches a real user manager.

Fields marked Release 2 (`entry_name`, `thumbnail`, `until`,
`next_change_in_s`, `cover_thumbnails`, `open_pages`) are not sent by any
released app yet. Only `two-outputs` carries them, so the other fixtures
show how the panel degrades without them.

Run as a script to write one JSON file per fixture:
`python3 companion_fixtures.py OUTPUT_DIR MEDIA_DIR`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

MEDIA = "@MEDIA@"

PLAYLISTS = [
    {"id": "frog-day", "name": "Frog day", "entries": 8},
    {"id": "frog-night", "name": "Frog night", "entries": 6},
    {"id": "mc-day", "name": "MC day", "entries": 4},
    {"id": "cozy-rain", "name": "Cozy rain", "entries": 4},
    {"id": "all", "name": "All wallpapers", "entries": 30},
]

SCHEDULES = [
    {
        "id": "daytime",
        "connector": None,
        "playlist_id": "frog-day",
        "playlist": "Frog day",
        "months": [],
        "weekdays": [],
        "start": "07:00",
        "end": "18:00",
        "enabled": True,
        "selected": True,
        "in_force": True,
    },
    {
        "id": "evening",
        "connector": None,
        "playlist_id": "frog-night",
        "playlist": "Frog night",
        "months": [],
        "weekdays": [],
        "start": "18:00",
        "end": "07:00",
        "enabled": True,
        "selected": False,
        "in_force": False,
    },
]

# Wallpapers: entry id -> (still file name, kind). Stills follow the app's
# pairing convention `<video stem>-still.png`.
WALLPAPERS = {
    "lily-pond": ("lily-pond-still.png", "video"),
    "rainy-window": ("rainy-window-still.png", "video"),
    "alpine-morning": ("alpine-morning.png", "still"),
    "cozy-cabin": ("cozy-cabin-still.png", "video"),
}


def playlist_name(playlist_id: str) -> str:
    return next(row["name"] for row in PLAYLISTS if row["id"] == playlist_id)


def display(
    connector: str,
    entry_id: str,
    playlist_id: str,
    *,
    route: str = "schedule",
    playback: str = "playing",
    cycle: bool = True,
    shuffle: bool = False,
    error: str = "",
    renderer_failed: bool = False,
    taboo: bool = False,
) -> dict[str, Any]:
    still, kind = WALLPAPERS[entry_id]
    manual = route == "manual"
    return {
        "connector": connector,
        "connected": True,
        "assignment_source": "default",
        "assigned_playlist_id": "all",
        "assigned_playlist": "All wallpapers",
        "playlist_id": playlist_id,
        "playlist": playlist_name(playlist_id),
        "entry_id": entry_id,
        "entry_taboo": taboo,
        "kind": kind,
        "still": f"{MEDIA}/{still}",
        "motion_active": playback == "playing" and kind != "still",
        "route_source": route,
        "manual_override": manual,
        "schedule_rule_id": None if manual else "daytime",
        "playback_state": playback,
        "paused": playback == "paused",
        "stopped": playback == "stopped",
        "shuffle": shuffle,
        "shuffle_default": False,
        "shuffle_source": "config",
        "cycle_enabled": cycle,
        "cycle_default": True,
        "cycle_source": "config" if cycle else "manual",
        "renderer_failed": renderer_failed,
        "last_error": error,
        "automatic_retry": None,
    }


def status(mode: str, displays: list[dict[str, Any]], **overrides: Any) -> dict[str, Any]:
    """A status-v2 snapshot shaped like the Rust runtime's `Status`."""
    first = displays[0]
    sources = {row["route_source"] == "manual" for row in displays}
    states = {row["playback_state"] for row in displays}
    playlists = {row["playlist_id"] for row in displays}
    summary = playlist_name(next(iter(playlists))) if len(playlists) == 1 else "Multiple displays"
    snapshot: dict[str, Any] = {
        "loaded_config_sha256": "0" * 64,
        "supported_config_schemas": [4, 5],
        "runtime_version": "0.1.4",
        "runtime_executable": "/run/current-system/sw/bin/wall-in-one-service",
        "power_source": "ac",
        "power_available": True,
        "stop_animations_on_battery": False,
        "animations_inhibited": False,
        "animation_inhibition_reason": "",
        "status_version": 2,
        "runtime_instance": "fixture-instance",
        "config_epoch": 7,
        "config_generation": "fixture-generation",
        "config_path": "/home/vmtester/.local/state/wall-in-one/runtime.json",
        "display_mode": mode,
        "theme_source": {
            "configured": first["connector"],
            "effective": first["connector"] if mode == "independent" else None,
            "fallback": False,
        },
        "playlist_id": next(iter(playlists)) if len(playlists) == 1 else "",
        "playlist": summary,
        "source": "mixed" if len(sources) > 1 else ("manual" if True in sources else "schedule"),
        "entry_id": first["entry_id"],
        "entry_taboo": any(row["entry_taboo"] for row in displays),
        "kind": first["kind"],
        "still": first["still"],
        "motion_active": any(row["motion_active"] for row in displays),
        "renderer_failed": any(row["renderer_failed"] for row in displays),
        "playback_state": next(iter(states)) if len(states) == 1 else "mixed",
        "paused": states == {"paused"},
        "stopped": states == {"stopped"},
        "shuffle": all(row["shuffle"] for row in displays),
        "shuffle_default": False,
        "shuffle_source": "config",
        "cycle_enabled": all(row["cycle_enabled"] for row in displays),
        "cycle_default": True,
        "cycle_source": "config" if all(row["cycle_enabled"] for row in displays) else "manual",
        "last_error": "",
        "output_discovery_error": "",
        "automatic_retry": None,
        "taboo_entries": [],
        "taboo_entries_omitted": 0,
        "playlists": [
            dict(row, active=row["id"] in playlists) for row in PLAYLISTS
        ],
        "schedule": {
            "following": True not in sources,
            "playlist_id": "frog-day",
            "playlist": "Frog day",
            "rule_id": "daytime",
        },
        "schedules": SCHEDULES,
        "displays": displays,
    }
    snapshot.update(overrides)
    return snapshot


def _mirrored(entry_id: str, playlist_id: str, connectors: tuple[str, ...] = ("eDP-1", "eDP-2"), **kwargs: Any):
    return [display(connector, entry_id, playlist_id, **kwargs) for connector in connectors]


def _two_outputs() -> dict[str, Any]:
    left = display("eDP-1", "lily-pond", "frog-day")
    right = display("eDP-2", "rainy-window", "frog-day")
    # Release 2 fields, in the shape the README contract asks for.
    left.update(
        entry_name="Lily pond",
        thumbnail=f"{MEDIA}/thumbs/lily-pond.png",
        next_change_in_s=720,
    )
    left["until"] = "18:00"
    right.update(
        entry_name="Rainy window",
        thumbnail=f"{MEDIA}/thumbs/rainy-window.png",
        next_change_in_s=1500,
    )
    right["until"] = "18:00"
    snapshot = status(
        "independent",
        [left, right],
        open_pages=["library:problems", "settings:battery", "settings:log", "playlist:", "displays:"],
    )
    covers = {
        "frog-day": ["lily-pond.png", "rainy-window.png"],
        "frog-night": ["rainy-window.png"],
        "cozy-rain": ["cozy-cabin.png"],
    }
    for row in snapshot["playlists"]:
        if row["id"] in covers:
            row["cover_thumbnails"] = [f"{MEDIA}/thumbs/{name}" for name in covers[row["id"]]]
    return snapshot


def _mixed() -> dict[str, Any]:
    return status(
        "independent",
        [
            display("eDP-1", "lily-pond", "frog-day"),
            display("eDP-2", "rainy-window", "frog-night", route="manual", playback="paused"),
        ],
    )


def _error() -> dict[str, Any]:
    failure = "mpvpaper exited with status 1 on eDP-2"
    return status(
        "independent",
        [
            display("eDP-1", "lily-pond", "frog-day"),
            display("eDP-2", "rainy-window", "frog-day", error=failure, renderer_failed=True),
        ],
        last_error=failure,
    )


def _battery() -> dict[str, Any]:
    return status(
        "mirrored",
        _mirrored("lily-pond", "frog-day"),
        power_source="battery",
        stop_animations_on_battery=True,
        animations_inhibited=True,
        animation_inhibition_reason="battery",
        motion_active=False,
    )


def _skipped() -> dict[str, Any]:
    return status(
        "mirrored",
        _mirrored("alpine-morning", "mc-day", connectors=("eDP-1",)),
        taboo_entries=[
            {
                "playlist_id": "mc-day",
                "playlist": "MC day",
                "entry_id": "nether-portal",
                "kind": "scene",
                "scene_id": "2811043501",
                "reason": "renderer crashed three times",
                "source": "renderer",
                "durable": True,
                "observed_config_epoch": 7,
            }
        ],
    )


def unit(
    active: str = "inactive",
    result: str = "success",
    *,
    load: str = "loaded",
    sub: str | None = None,
    main: int = 0,
    pre: int = 0,
) -> dict[str, Any]:
    """`systemctl show` properties, as the keep-alive parses them."""
    substate = sub or {"active": "running", "activating": "start-pre", "failed": "failed"}.get(active, "dead")
    return {
        "LoadState": load,
        "ActiveState": active,
        "SubState": substate,
        "Result": result,
        "ExecMainStatus": main,
        "ExecStartPre": [
            "{ path=wall-in-one ; argv[]=wall-in-one --service-startup-prepare ; code=exited ; status=0 }",
            "{ path=wall-in-one-service ; argv[]=wall-in-one-service --check-config ; code=exited ; "
            f"status={pre} }}",
        ],
    }


def unit_text(properties: dict[str, Any]) -> str:
    lines = []
    for key, value in properties.items():
        for item in value if isinstance(value, list) else [value]:
            lines.append(f"{key}={item}")
    return "\n".join(lines) + "\n"


START_FAILED = {
    "exit": 1,
    "stderr": "Job for wall-in-one.service failed because the control process exited with error code.",
}


# Ordered as the VM preview captures them. "stale" follows a healthy
# two-display snapshot because a stale panel keeps the last good one.
FIXTURES: dict[str, dict[str, Any]] = {
    "two-outputs": {
        "title": "Two outputs, each from the schedule (with Release 2 fields)",
        "exit": 0,
        "status": _two_outputs(),
    },
    "stale": {
        "title": "Status unavailable; last known state",
        "exit": 75,
        "stderr": "error: runtime status is temporarily unavailable",
    },
    "mirrored": {
        "title": "One wallpaper on both displays",
        "exit": 0,
        "status": status("mirrored", _mirrored("lily-pond", "frog-day")),
    },
    "mixed": {
        "title": "Separate displays in a mixed state",
        "exit": 0,
        "status": _mixed(),
    },
    "your-pick": {
        "title": "Your pick",
        "exit": 0,
        "status": status("mirrored", _mirrored("cozy-cabin", "cozy-rain", route="manual", cycle=False)),
    },
    "battery": {
        "title": "Animations paused on battery",
        "exit": 0,
        "status": _battery(),
    },
    "skipped": {
        "title": "A skipped wallpaper",
        "exit": 0,
        "status": _skipped(),
    },
    "error": {
        "title": "A playback error",
        "exit": 0,
        "status": _error(),
    },
    "starting": {
        "title": "Starting: systemd is running the unit's preflight",
        "exit": 3,
        "stderr": "error: Wall-in-One is not running",
        "unit": unit("activating"),
        "settle": {"lifecycle": "starting", "starts": 0},
    },
    "restarting": {
        "title": "Stopped; restarting with backoff after a failed start",
        "exit": 3,
        "stderr": "error: Wall-in-One is not running",
        "unit": unit("failed", "exit-code", main=1),
        "start": START_FAILED,
        "settle": {"lifecycle": "restarting", "starts": 1},
    },
    "config-error": {
        "title": "The configuration stops the unit (exit 78)",
        "exit": 3,
        "stderr": "error: Wall-in-One is not running",
        "unit": unit("failed", "exit-code", pre=78),
        "start": START_FAILED,
        "settle": {"lifecycle": "config-error", "starts": 0},
    },
    "updating": {
        "title": "The app's upgrade holds its locks; no restart",
        "exit": 3,
        "stderr": "error: Wall-in-One is not running",
        "unit": unit("inactive"),
        "lock": "deployed-upgrade",
        "settle": {"lifecycle": "updating", "starts": 0},
    },
    "not-installed": {
        "title": "No user unit: not installed, never started",
        "exit": 3,
        "stderr": "error: Wall-in-One is not running",
        "unit": unit("inactive", load="not-found"),
        "settle": {"lifecycle": "not-installed", "starts": 0},
    },
}


def materialize(media_dir: str) -> dict[str, dict[str, Any]]:
    """The fixtures with `@MEDIA@` replaced by a real directory."""
    text = json.dumps(FIXTURES).replace(MEDIA, media_dir)
    return json.loads(text)


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 64
    output, media = Path(argv[1]), argv[2]
    output.mkdir(parents=True, exist_ok=True)
    fixtures = materialize(media)
    for name, fixture in fixtures.items():
        (output / f"{name}.json").write_text(json.dumps(fixture, indent=2) + "\n", encoding="utf-8")
        if fixture.get("status") is not None:
            # What the fake `ctl status` prints, one line like the runtime.
            (output / f"{name}.status").write_text(json.dumps(fixture["status"]) + "\n", encoding="utf-8")
        # What the fake `systemctl --user show` prints; a healthy runtime's
        # unit is simply active.
        (output / f"{name}.unit").write_text(unit_text(fixture.get("unit") or unit("active")), encoding="utf-8")
    (output / "order").write_text("\n".join(fixtures) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

