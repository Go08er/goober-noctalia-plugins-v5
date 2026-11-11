#!/usr/bin/env python3
"""Deterministic request-budget, compatibility, and presentation tests.

The suite never contacts Hydra.  A curl fixture serves a coherent evaluation
and records each logical HTTP request.  The pre-refactor helper is vendored in
tests/fixtures (Git blob 6c6b255, from commit 9be750a) so presentation parity is
checked against the actual old implementation instead of a hand-written
expectation, without needing Git history.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import tomllib
import unittest
from pathlib import Path

import compare_live
from presentation_facts import GATE_FACTS, presentation_projection


PLUGIN = Path(__file__).resolve().parents[1]
REPOSITORY = PLUGIN.parent
HELPER = PLUGIN / "scripts" / "hydra-channel-progress"
BASELINE = Path(__file__).resolve().parent / "fixtures" / "hydra-channel-progress.baseline"
BASELINE_BLOB = "6c6b255f09836afc3543c479341bf54f15d5d6fb"
START_TIME = 1_700_000_000
EVAL_ID = "424242"
EVAL_REVISION = "abcdef1234567890abcdef1234567890abcdef12"
OTHER_REVISION = "1111111111111111111111111111111111111111"


def discover_luau() -> Path | None:
    """Find the standalone Luau runtime without requiring it on PATH."""
    candidates: list[Path] = []
    configured = os.environ.get("LUAU")
    if configured:
        candidates.append(Path(configured))
    found = shutil.which("luau")
    if found:
        candidates.append(Path(found))
    compiler = shutil.which("luau-compile")
    if compiler:
        candidates.append(Path(compiler).with_name("luau"))
    store = Path("/nix/store")
    if store.is_dir():
        candidates.extend(sorted(store.glob("*-luau-*/bin/luau"), reverse=True))
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


FAKE_CURL = r"""#!/usr/bin/env bash
set -u

method="GET"
accept=""
output=""
headers=""
write_out=""
url=""
max_bytes=0
proto=""
proto_redir=""
while (($# > 0)); do
  case "$1" in
    --proto)
      proto="$2"; shift 2 ;;
    --proto-redir)
      proto_redir="$2"; shift 2 ;;
    --max-filesize)
      max_bytes="$2"; shift 2 ;;
    -H|--header)
      if [[ "${2:-}" == User-Agent:* ]]; then
        printf '%s\n' "${2:-}" >> "$HYDRA_FAKE_REQUEST_LOG.agents"
      else
        accept="${2:-}"
      fi
      shift 2
      ;;
    -o|--output)
      output="${2:-}"
      shift 2
      ;;
    -D|--dump-header)
      headers="${2:-}"
      shift 2
      ;;
    -w|--write-out)
      write_out="${2:-}"
      shift 2
      ;;
    -I|--head)
      method="HEAD"
      shift
      ;;
    --request)
      method="${2:-GET}"
      shift 2
      ;;
    --connect-timeout|--max-time|--retry|--retry-delay)
      shift 2
      ;;
    --*)
      shift
      ;;
    -*)
      shift
      ;;
    http://*|https://*)
      url="$1"
      shift
      ;;
    *)
      shift
      ;;
  esac
done

if [[ "${HYDRA_FAKE_REQUIRE_BOUNDS:-0}" == 1 ]]; then
  [[ "$proto" == '=https' && "$proto_redir" == '=https' && "$max_bytes" -gt 0 ]] || exit 99
fi
printf '%s\t%s\t%s\n' "$method" "$accept" "$url" >> "$HYDRA_FAKE_REQUEST_LOG"
if [[ -n "${HYDRA_FAKE_DELAY:-}" ]]; then
  # Behave like one curl process: a TERM ends the request and its sleeper.
  sleep "$HYDRA_FAKE_DELAY" &
  sleeper=$!
  trap 'kill "$sleeper" 2>/dev/null; exit 143' TERM INT
  wait "$sleeper"
  trap - TERM INT
fi
if [[ -n "${HYDRA_FAKE_FAIL_PATTERN:-}" && "$url" == *"$HYDRA_FAKE_FAIL_PATTERN"* ]]; then
  exit 22
fi
if [[ "${HYDRA_FAKE_DISCOVERY_OUTAGE:-0}" == "1" ]]; then
  case "$url" in
    https://nix-channels.s3.amazonaws.com/*|https://channels.nixos.org/nixos-*.*/git-revision)
      exit 22
      ;;
  esac
fi

status="200"
if [[ -n "${HYDRA_FAKE_404_PATTERN:-}" && "$url" == *"$HYDRA_FAKE_404_PATTERN"* ]]; then
  status="404"
fi
location=""
body_file=""
case "$url" in
  https://channels.nixos.org/nixos-unstable/git-revision|https://channels.nixos.org/nixos-26.05/git-revision|https://channels.nixos.org/nixos-25.11/git-revision)
    body_file="$HYDRA_FIXTURE_DIR/channel-revision.txt"
    ;;
  https://nix-channels.s3.amazonaws.com/*)
    body_file="$HYDRA_FIXTURE_DIR/channel-listing.xml"
    ;;
  https://hydra.nixos.org/jobset/nixos/unstable/evals|https://hydra.nixos.org/jobset/nixos/release-26.05/evals|https://hydra.nixos.org/jobset/nixos/release-25.11/evals)
    if [[ "$accept" == *application/json* ]]; then
      body_file="$HYDRA_FIXTURE_DIR/evals.json"
    else
      body_file="$HYDRA_FIXTURE_DIR/evals.html"
    fi
    ;;
  https://hydra.nixos.org/jobset/nixos/unstable/latest-eval)
    status="302"
    location="https://hydra.nixos.org/eval/424200?name=unstable"
    ;;
  https://hydra.nixos.org/eval/424242|https://hydra.nixos.org/eval/424243)
    if [[ "$accept" == *application/json* ]]; then
      body_file="$HYDRA_FIXTURE_DIR/eval.json"
    else
      body_file="$HYDRA_FIXTURE_DIR/eval.html"
    fi
    ;;
  https://hydra.nixos.org/eval/424242/job/tested|https://hydra.nixos.org/eval/424243/job/tested)
    body_file="$HYDRA_FIXTURE_DIR/gate.json"
    ;;
  https://hydra.nixos.org/build/9191/constituents)
    body_file="$HYDRA_FIXTURE_DIR/constituents.json"
    ;;
  *)
    exit 22
    ;;
esac
if [[ "$status" == "404" ]]; then
  body_file=""
fi
if [[ -n "$body_file" && "$max_bytes" -gt 0 ]] && (( $(wc -c < "$body_file") > max_bytes )); then
  exit 63
fi

header_text="HTTP/1.1 $status Fixture\r\nContent-Type: text/plain\r\n"
if [[ -n "$location" ]]; then
  header_text+="Location: $location\r\n"
fi
header_text+="\r\n"
if [[ -n "$headers" && "$headers" != "/dev/null" ]]; then
  printf '%b' "$header_text" > "$headers"
elif [[ "$method" == "HEAD" && -z "$output" ]]; then
  printf '%b' "$header_text"
fi

if [[ "$method" != "HEAD" && -n "$body_file" ]]; then
  if [[ -n "$output" && "$output" != "/dev/null" ]]; then
    cat "$body_file" > "$output"
  else
    cat "$body_file"
  fi
fi
if [[ -n "$write_out" ]]; then
  printf '%s' "${write_out//\%\{http_code\}/$status}"
fi
"""


def session_members(session: int) -> list[int]:
    """Live processes in a session, including any that left their group."""
    members = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            fields = (entry / "stat").read_text().rsplit(")", 1)[1].split()
        except (OSError, IndexError):
            continue
        if int(fields[3]) == session and fields[0] not in ("Z", "X"):
            members.append(int(entry.name))
    return members


def wait_for_empty_session(session: int, timeout: float) -> list[int]:
    deadline = time.monotonic() + timeout
    while True:
        members = session_members(session)
        if not members or time.monotonic() > deadline:
            return members
        time.sleep(0.05)


def kill_session(session: int) -> None:
    """Kill only processes in a session this test created, by exact PID."""
    for pid in session_members(session):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    wait_for_empty_session(session, 5)


def lock_is_free(lock: Path) -> bool:
    return subprocess.run(["flock", "-n", str(lock), "true"], check=False).returncode == 0


class FixtureRun:
    def __init__(self) -> None:
        self._temp = tempfile.TemporaryDirectory(prefix="hydra-request-budget-")
        self.root = Path(self._temp.name)
        self.bin = self.root / "bin"
        self.fixture = self.root / "fixture"
        self.cache_home = self.root / "cache"
        self.log = self.root / "requests.log"
        self.now_file = self.root / "now"
        self.baseline = self.root / "hydra-channel-progress.old"
        self.bin.mkdir()
        self.fixture.mkdir()
        self.cache_home.mkdir()
        self.log.write_text("", encoding="utf-8")
        self.set_now(START_TIME)
        self._write_fixtures()
        self._write_tools()
        self._write_baseline()

    def close(self) -> None:
        self._temp.cleanup()

    def _write_fixtures(self) -> None:
        (self.fixture / "channel-revision.txt").write_text(
            OTHER_REVISION + "\n", encoding="utf-8"
        )
        (self.fixture / "channel-listing.xml").write_text(
            "<ListBucketResult><CommonPrefixes><Prefix>nixos-26.05/</Prefix>"
            "</CommonPrefixes></ListBucketResult>\n",
            encoding="utf-8",
        )
        (self.fixture / "evals.json").write_text(
            json.dumps(
                {
                    "evals": [
                        {
                            "id": int(EVAL_ID),
                            "jobsetevalinputs": {
                                "nixpkgs": {"revision": EVAL_REVISION}
                            },
                        }
                    ]
                }
            )
            + "\n",
            encoding="utf-8",
        )
        (self.fixture / "evals.html").write_text(
            f'<a href="/eval/{EVAL_ID}">latest evaluation</a>\n', encoding="utf-8"
        )
        (self.fixture / "eval.json").write_text(
            json.dumps(
                {"jobsetevalinputs": {"nixpkgs": {"revision": EVAL_REVISION}}}
            )
            + "\n",
            encoding="utf-8",
        )
        (self.fixture / "eval.html").write_text(
            textwrap.dedent(
                f"""\
                <html><body>
                <span>nixos-26.11pre999.{EVAL_REVISION[:12]}</span>
                <ul class="nav nav-tabs">
                  <li>Queued Jobs (10)</li>
                  <li>Still Succeeding Jobs (70)</li>
                  <li>Still Failing Jobs (2)</li>
                  <li>Newly Succeeding Jobs (15)</li>
                  <li>Newly Failing Jobs (1)</li>
                  <li>Aborted / Timed out Jobs (0)</li>
                  <li>New Jobs (2)</li>
                </ul>
                <div class="tab-content"></div>
                </body></html>
                """
            ),
            encoding="utf-8",
        )
        self.set_gate(finished=False)
        constituents = [
            {"finished": 1, "buildstatus": 0} for _ in range(6)
        ] + [{"finished": 0, "buildstatus": 0} for _ in range(4)]
        (self.fixture / "constituents.json").write_text(
            json.dumps(constituents) + "\n", encoding="utf-8"
        )

    def _write_tools(self) -> None:
        curl = self.bin / "curl"
        curl.write_text(FAKE_CURL, encoding="utf-8")
        curl.chmod(0o755)
        real_date = shutil.which("date")
        assert real_date is not None
        date = self.bin / "date"
        date.write_text(
            "#!/usr/bin/env bash\n"
            "case ${1:-} in\n"
            "  +%s) cat \"$HYDRA_FAKE_NOW_FILE\" ;;\n"
            "  +%Y) printf '2026\\n' ;;\n"
            "  +%m) printf '08\\n' ;;\n"
            f"  *) exec {real_date!s} \"$@\" ;;\n"
            "esac\n",
            encoding="utf-8",
        )
        date.chmod(0o755)

    def _write_baseline(self) -> None:
        self.baseline.write_bytes(BASELINE.read_bytes())
        self.baseline.chmod(0o755)

    def set_gate(self, *, finished: bool, buildstatus: int = 0) -> None:
        gate = {
            "id": 9191,
            "finished": 1 if finished else 0,
            "buildstatus": buildstatus,
            "starttime": 1_699_999_000,
            "nixname": f"nixos-system-test.{EVAL_REVISION[:12]}",
        }
        (self.fixture / "gate.json").write_text(
            json.dumps(gate) + "\n", encoding="utf-8"
        )

    def set_published(self, published: bool) -> None:
        revision = EVAL_REVISION if published else OTHER_REVISION
        (self.fixture / "channel-revision.txt").write_text(
            revision + "\n", encoding="utf-8"
        )

    def set_now(self, value: int) -> None:
        self.now_file.write_text(f"{value}\n", encoding="utf-8")

    def set_channel_listing(self, *channels: str) -> None:
        prefixes = "".join(
            f"<CommonPrefixes><Prefix>{channel}/</Prefix></CommonPrefixes>"
            for channel in channels
        )
        (self.fixture / "channel-listing.xml").write_text(
            f"<ListBucketResult>{prefixes}</ListBucketResult>\n",
            encoding="utf-8",
        )

    def environment(self, **extra: str) -> dict[str, str]:
        env = os.environ.copy()
        env.update(
            {
                "PATH": f"{self.bin}:{env.get('PATH', '')}",
                "XDG_CACHE_HOME": str(self.cache_home),
                "HOME": str(self.root / "home"),
                "HYDRA_FIXTURE_DIR": str(self.fixture),
                "HYDRA_FAKE_REQUEST_LOG": str(self.log),
                "HYDRA_FAKE_NOW_FILE": str(self.now_file),
                "LC_ALL": "C",
            }
        )
        env.update(extra)
        return env

    def run(
        self,
        helper: Path = HELPER,
        *,
        channel: str = "nixos-unstable",
        extra_args: tuple[str, ...] = (),
        check: bool = True,
        env: dict[str, str] | None = None,
    ) -> tuple[dict[str, object], subprocess.CompletedProcess[str]]:
        completed = subprocess.run(
            [str(helper), "--channel", channel, *extra_args],
            cwd=REPOSITORY,
            env=env or self.environment(),
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=20,
            check=False,
        )
        if check:
            if completed.returncode != 0 or completed.stdout.strip() == "":
                raise AssertionError(
                    f"helper failed ({completed.returncode}):\n"
                    f"stdout={completed.stdout!r}\nstderr={completed.stderr!r}"
                )
        try:
            payload = json.loads(completed.stdout.strip().splitlines()[-1])
        except (IndexError, json.JSONDecodeError) as exc:
            raise AssertionError(
                f"helper did not emit one JSON payload:\n"
                f"stdout={completed.stdout!r}\nstderr={completed.stderr!r}"
            ) from exc
        return payload, completed

    def requests(self) -> list[tuple[str, str, str]]:
        if not self.log.exists():
            return []
        rows = []
        for line in self.log.read_text(encoding="utf-8").splitlines():
            method, accept, url = line.split("\t", 2)
            rows.append((method, accept, url))
        return rows

    def clear_requests(self) -> None:
        """Forget the requests so far: the request log and the User-Agent log."""
        self.log.write_text("", encoding="utf-8")
        self.log.with_name(self.log.name + ".agents").write_text("", encoding="utf-8")

    def user_agents(self) -> list[str]:
        """The User-Agent header of each request, in order (empty if none sent)."""
        agents = self.log.with_name(self.log.name + ".agents")
        if not agents.exists():
            return []
        return agents.read_text(encoding="utf-8").splitlines()

    @property
    def cache_file(self) -> Path:
        return self.cache_home / "hydra-update-examiner" / "state.json"

    @property
    def lock_file(self) -> Path:
        return self.cache_home / "hydra-update-examiner" / "state.lock"


class RequestBudgetTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = FixtureRun()

    def tearDown(self) -> None:
        self.fixture.close()

    @staticmethod
    def ttl(name: str) -> int:
        source = HELPER.read_text(encoding="utf-8")
        pattern = rf"(?:readonly\s+)?{re.escape(name)}\s*=\s*['\"]?([0-9]+)"
        match = re.search(pattern, source)
        if match is None:
            raise AssertionError(f"helper does not declare numeric {name}")
        return int(match.group(1))

    @staticmethod
    def presentation_projection(payload: dict[str, object]) -> dict[str, object]:
        # Shared with compare_live.py; see presentation_facts.py.
        return presentation_projection(payload)

    @staticmethod
    def blockers(payload: dict[str, object]) -> tuple[object, object, object]:
        facts = payload["facts"]
        assert isinstance(facts, dict)
        return (facts.get("gateFailed"), facts.get("gatePending"), facts.get("gateTotal"))

    def test_cold_cache_and_immediate_reuse(self) -> None:
        first, _ = self.fixture.run()
        self.assertEqual(first["state"], "running")
        self.assertEqual(len(self.fixture.requests()), 5)
        self.assertTrue(self.fixture.cache_file.is_file())
        self.assertLessEqual(self.fixture.cache_file.stat().st_size, 65_536)
        cache = json.loads(self.fixture.cache_file.read_text(encoding="utf-8"))
        self.assertEqual(cache["schema"], 3)
        self.assertEqual(set(cache), {"schema", "channelKey", "entry"})
        identity_request = self.fixture.requests()[1]
        self.assertEqual(identity_request[0], "GET")
        self.assertEqual(identity_request[1], "Accept: text/html")

        self.fixture.clear_requests()
        second, _ = self.fixture.run()
        self.assertEqual(second, first)
        self.assertEqual(self.fixture.requests(), [])

    def test_steady_state_refresh_costs_one_request(self) -> None:
        self.fixture.run(self.fixture.baseline)
        self.assertEqual(len(self.fixture.requests()), 6)
        self.fixture.clear_requests()
        self.fixture.run()
        self.fixture.clear_requests()
        self.fixture.set_now(START_TIME + self.ttl("PROGRESS_TTL_SECONDS") + 1)
        refreshed, _ = self.fixture.run()
        requests = self.fixture.requests()
        self.assertEqual(refreshed["state"], "running")
        self.assertEqual(len(requests), 1, requests)
        self.assertEqual(requests[0][2], f"https://hydra.nixos.org/eval/{EVAL_ID}")

        self.fixture.clear_requests()
        self.fixture.run(self.fixture.baseline)
        self.assertEqual(len(self.fixture.requests()), 6)

    def test_explicit_force_refresh_bypasses_live_ttls(self) -> None:
        first, _ = self.fixture.run()
        self.fixture.clear_requests()
        refreshed, _ = self.fixture.run(extra_args=("--force-refresh",))
        urls = [request[2] for request in self.fixture.requests()]
        self.assertEqual(
            self.presentation_projection(refreshed),
            self.presentation_projection(first),
        )
        self.assertEqual(len(urls), 5, urls)
        self.assertIn(
            "https://hydra.nixos.org/jobset/nixos/unstable/evals", urls
        )
        self.assertIn(f"https://hydra.nixos.org/eval/{EVAL_ID}", urls)

    def test_default_hourly_steady_poll_avoids_gate_chain(self) -> None:
        self.fixture.run()
        self.fixture.clear_requests()
        self.fixture.set_now(START_TIME + 3601)
        refreshed, _ = self.fixture.run()
        urls = [request[2] for request in self.fixture.requests()]
        self.assertEqual(refreshed["presentationState"], "running")
        self.assertEqual(
            urls,
            [
                "https://hydra.nixos.org/jobset/nixos/unstable/evals",
                f"https://hydra.nixos.org/eval/{EVAL_ID}",
            ],
        )

    def test_candidate_rollover_replaces_live_slot_without_history(self) -> None:
        self.fixture.run()
        next_eval = "424243"
        (self.fixture.fixture / "evals.html").write_text(
            f'<a href="/eval/{next_eval}">latest evaluation</a>\n',
            encoding="utf-8",
        )
        self.fixture.clear_requests()
        self.fixture.set_now(START_TIME + self.ttl("IDENTITY_TTL_SECONDS") + 1)
        payload, _ = self.fixture.run()
        urls = [request[2] for request in self.fixture.requests()]
        self.assertIn(f"https://hydra.nixos.org/eval/{next_eval}", urls)
        self.assertNotIn(f"https://hydra.nixos.org/eval/{EVAL_ID}", urls)
        self.assertEqual(payload["facts"]["evalId"], int(next_eval))
        cache = json.loads(self.fixture.cache_file.read_text(encoding="utf-8"))
        self.assertEqual(cache["entry"]["candidate"]["id"], int(next_eval))

    def test_stable_alias_discovery_is_not_repeated(self) -> None:
        first, _ = self.fixture.run(channel="nixos-stable")
        self.assertEqual(first["channel"], "nixos-26.05")
        first_urls = [request[2] for request in self.fixture.requests()]
        self.assertEqual(
            first_urls.count("https://nix-channels.s3.amazonaws.com/?delimiter=/"), 1
        )

        self.fixture.clear_requests()
        self.fixture.set_now(START_TIME + self.ttl("CHANNEL_TTL_SECONDS") + 1)
        second, _ = self.fixture.run(channel="nixos-stable")
        self.assertEqual(second["channel"], "nixos-26.05")
        second_urls = [request[2] for request in self.fixture.requests()]
        self.assertNotIn(
            "https://nix-channels.s3.amazonaws.com/?delimiter=/", second_urls
        )

    def test_provisional_stable_alias_is_rechecked_until_current_exists(self) -> None:
        self.fixture.set_channel_listing("nixos-25.11")
        fallback, _ = self.fixture.run(channel="nixos-stable")
        self.assertEqual(fallback["channel"], "nixos-25.11")

        self.fixture.clear_requests()
        self.fixture.set_now(
            START_TIME + self.ttl("PROVISIONAL_DISCOVERY_TTL_SECONDS") - 1
        )
        cached, _ = self.fixture.run(channel="nixos-stable")
        self.assertEqual(cached["channel"], "nixos-25.11")
        self.assertNotIn(
            "https://nix-channels.s3.amazonaws.com/?delimiter=/",
            [request[2] for request in self.fixture.requests()],
        )

        self.fixture.set_channel_listing("nixos-26.05", "nixos-25.11")
        self.fixture.clear_requests()
        self.fixture.set_now(
            START_TIME + self.ttl("PROVISIONAL_DISCOVERY_TTL_SECONDS") + 1
        )
        current, _ = self.fixture.run(channel="nixos-stable")
        self.assertEqual(current["channel"], "nixos-26.05")
        self.assertIn(
            "https://nix-channels.s3.amazonaws.com/?delimiter=/",
            [request[2] for request in self.fixture.requests()],
        )

    def test_provisional_alias_outage_serves_cached_fallback(self) -> None:
        self.fixture.set_channel_listing("nixos-25.11")
        known, _ = self.fixture.run(channel="nixos-stable")
        self.assertEqual(known["channel"], "nixos-25.11")

        self.fixture.clear_requests()
        self.fixture.set_now(
            START_TIME + self.ttl("PROVISIONAL_DISCOVERY_TTL_SECONDS") + 1
        )
        stale, _ = self.fixture.run(
            channel="nixos-stable",
            env=self.fixture.environment(HYDRA_FAKE_DISCOVERY_OUTAGE="1"),
        )
        self.assertEqual(stale["state"], "stale")
        self.assertEqual(stale["channel"], "nixos-25.11")
        self.assertEqual(stale["presentationState"], known["presentationState"])

    def test_channel_change_overwrites_the_single_cache_slot(self) -> None:
        self.fixture.run(channel="nixos-unstable")
        unstable_cache = json.loads(
            self.fixture.cache_file.read_text(encoding="utf-8")
        )
        self.fixture.run(channel="nixos-stable")
        stable_cache = json.loads(self.fixture.cache_file.read_text(encoding="utf-8"))
        self.assertEqual(set(stable_cache), {"schema", "channelKey", "entry"})
        self.assertNotEqual(stable_cache["channelKey"], unstable_cache["channelKey"])
        self.assertEqual(stable_cache["entry"]["discovery"]["configured"], "nixos-stable")

    def test_presentation_matches_pre_refactor_helper(self) -> None:
        old, _ = self.fixture.run(self.fixture.baseline)
        old_requests = self.fixture.requests()
        self.fixture.clear_requests()
        new, _ = self.fixture.run()
        new_requests = self.fixture.requests()
        self.assertEqual(self.presentation_projection(new), self.presentation_projection(old))
        self.assertEqual(len(old_requests), 6, old_requests)
        self.assertEqual(len(new_requests), 5, new_requests)

    def test_close_and_blocked_presentations_match_pre_refactor_helper(self) -> None:
        for label, finished, extra_args in (
            ("close", False, ("--close-threshold", "50")),
            ("blocked", True, ()),
        ):
            with self.subTest(label=label):
                self.fixture.set_gate(finished=finished)
                old, _ = self.fixture.run(
                    self.fixture.baseline, extra_args=extra_args
                )
                self.fixture.clear_requests()
                self.fixture.cache_file.unlink(missing_ok=True)
                new, _ = self.fixture.run(extra_args=extra_args)
                self.assertEqual(
                    self.presentation_projection(new),
                    self.presentation_projection(old),
                )
                self.fixture.clear_requests()

    def test_published_short_circuit_and_legacy_presentation(self) -> None:
        self.fixture.set_published(True)
        old, _ = self.fixture.run(self.fixture.baseline)
        self.fixture.clear_requests()
        new, _ = self.fixture.run()
        urls = [row[2] for row in self.fixture.requests()]
        self.assertEqual(new["state"], "published-paused")
        self.assertEqual(new["presentationState"], "launched")
        # The visual payload and all already-known eval facts stay compatible.
        # Gate facts are intentionally excluded: a cold published short-circuit
        # cannot know them without violating the no-gate/no-constituents rule.
        old_view = self.presentation_projection(old)
        new_view = self.presentation_projection(new)
        for key in GATE_FACTS:
            old_view.pop(key)
            new_view.pop(key)
        self.assertEqual(new_view, old_view)
        self.assertEqual(len(urls), 3, urls)
        self.assertNotIn(f"https://hydra.nixos.org/eval/{EVAL_ID}/job/tested", urls)
        self.assertNotIn("https://hydra.nixos.org/build/9191/constituents", urls)

    def test_published_cache_outage_exposes_stale_launched_provenance(self) -> None:
        """Pin the startup input that once rendered Launched with error chrome."""
        self.fixture.set_published(True)
        known, _ = self.fixture.run()
        self.assertEqual(known["presentationState"], "launched")
        self.assertEqual(known["text"], "Launched")

        self.fixture.clear_requests()
        age = self.ttl("PAUSED_IDENTITY_TTL_SECONDS") + 1
        self.fixture.set_now(START_TIME + age)
        stale, _ = self.fixture.run(
            env=self.fixture.environment(
                HYDRA_FAKE_FAIL_PATTERN="/jobset/nixos/unstable/evals"
            )
        )

        self.assertEqual(stale["state"], "stale")
        self.assertEqual(stale["presentationState"], "launched")
        self.assertEqual(stale["text"], "Launched")
        self.assertIs(stale["stale"], True)
        self.assertEqual(stale["error"], "candidate_unavailable")
        self.assertEqual(stale["url"], known["url"])
        self.assertEqual(stale["facts"], known["facts"])

    def test_malformed_successful_gate_responses_preserve_last_good_state(self) -> None:
        known, _ = self.fixture.run()
        cache = self.fixture.cache_home / "hydra-update-examiner" / "state.json"
        original = cache.read_bytes()
        for body in (
            "<html>temporarily unavailable</html>",
            "",
            "[]",
            "{}",
            '{"id":9191,"finished":0}\n{"id":9192,"finished":0}',
            '{"id":9191,"finished":"yes"}',
            '{"id":0,"finished":0}',
            '{"id":1e30,"finished":0}',
            '{"id":9007199254740992,"finished":0}',
            '{"id":9191,"finished":true,"buildstatus":"success"}',
            '{"id":9191,"finished":0,"starttime":[]}',
            '{"id":9191,"finished":0,"starttime":1e30}',
        ):
            with self.subTest(body=body):
                (self.fixture.fixture / "gate.json").write_text(body, encoding="utf-8")
                payload, _ = self.fixture.run(extra_args=("--force-refresh",))
                self.assertEqual(payload["state"], "stale")
                self.assertEqual(payload["text"], known["text"])
                self.assertEqual(payload["error"], "gate_invalid")
                self.assertEqual(cache.read_bytes(), original)

                cache.unlink()
                cold, _ = self.fixture.run()
                self.assertEqual(cold["state"], "error")
                self.assertEqual(cold["text"], "ERR")
                cache.write_bytes(original)

    def test_gate_integer_scientific_notation_is_normalized_not_fabricated(self) -> None:
        (self.fixture.fixture / "gate.json").write_text(
            '{"id":9.191e3,"finished":0,"buildstatus":null,"starttime":1e0}',
            encoding="utf-8",
        )
        payload, _ = self.fixture.run()
        self.assertIs(payload["stale"], False)
        cache = json.loads(self.fixture.cache_file.read_text(encoding="utf-8"))
        self.assertEqual(cache["entry"]["gate"]["id"], 9191)
        self.assertEqual(cache["entry"]["gate"]["starttime"], 1)
        self.assertIn("https://hydra.nixos.org/build/9191/constituents", [
            request[2] for request in self.fixture.requests()
        ])

    def test_terminal_gate_is_not_polled_again_for_same_eval(self) -> None:
        self.fixture.set_gate(finished=True)
        self.fixture.run()
        self.fixture.clear_requests()
        self.fixture.set_now(START_TIME + self.ttl("IDENTITY_TTL_SECONDS") + 1)
        paused, _ = self.fixture.run()
        urls = [row[2] for row in self.fixture.requests()]
        self.assertEqual(paused["state"], "paused")
        self.assertEqual(
            urls,
            [
                "https://channels.nixos.org/nixos-unstable/git-revision",
                "https://hydra.nixos.org/jobset/nixos/unstable/evals",
            ],
        )
        self.assertNotIn(f"https://hydra.nixos.org/eval/{EVAL_ID}", urls)
        self.assertNotIn(f"https://hydra.nixos.org/eval/{EVAL_ID}/job/tested", urls)
        self.assertNotIn("https://hydra.nixos.org/build/9191/constituents", urls)

    def test_terminal_gate_survives_failed_constituent_enrichment(self) -> None:
        self.fixture.set_gate(finished=True)
        paused, _ = self.fixture.run(
            env=self.fixture.environment(
                HYDRA_FAKE_FAIL_PATTERN="/build/9191/constituents"
            )
        )
        self.assertEqual(paused["state"], "paused")
        self.assertIs(paused["stale"], False)

        self.fixture.clear_requests()
        self.fixture.set_now(START_TIME + self.ttl("IDENTITY_TTL_SECONDS") + 1)
        again, _ = self.fixture.run()
        urls = [row[2] for row in self.fixture.requests()]
        self.assertEqual(again["state"], "paused")
        self.assertNotIn(f"https://hydra.nixos.org/eval/{EVAL_ID}/job/tested", urls)
        self.assertIn("https://hydra.nixos.org/build/9191/constituents", urls)
        cache = json.loads(self.fixture.cache_file.read_text())
        self.assertEqual(cache["entry"]["gate"]["total"], 10)

    def test_helper_output_has_no_user_visible_english(self) -> None:
        """HUE-1: wording comes from translations, not from the helper."""
        good, _ = self.fixture.run()
        self.fixture.set_now(START_TIME + self.ttl("PROGRESS_TTL_SECONDS") + 1)
        stale, _ = self.fixture.run(
            env=self.fixture.environment(HYDRA_FAKE_FAIL_PATTERN=f"/eval/{EVAL_ID}")
        )
        self.fixture.cache_file.unlink()
        error, _ = self.fixture.run(
            env=self.fixture.environment(HYDRA_FAKE_FAIL_PATTERN="/evals")
        )
        self.assertEqual(
            (good["state"], stale["state"], error["state"]), ("running", "stale", "error")
        )
        for payload in (good, stale, error):
            with self.subTest(state=payload["state"]):
                self.assertNotIn("tooltip", payload)
                self.assertNotIn("lastGoodTooltip", payload)
                serialized = json.dumps(payload)
                for english in ("Gate blockers", "Last known", "Refresh failed",
                                "Could not", "waiting for", "Right click"):
                    self.assertNotIn(english, serialized)
        self.assertEqual(stale["error"], "eval_progress_failed")
        self.assertEqual(stale["errorParams"], {"eval": EVAL_ID})
        self.assertEqual(error["error"], "candidate_unavailable")
        self.assertEqual(error["errorParams"], {"project": "nixos", "jobset": "unstable"})

    def test_all_requests_are_https_bounded_and_oversized_body_preserves_cache(self) -> None:
        env = self.fixture.environment(HYDRA_FAKE_REQUIRE_BOUNDS="1")
        known, _ = self.fixture.run(env=env)
        self.assertEqual(known["state"], "running")
        self.assertEqual(len(self.fixture.requests()), 5)
        original = self.fixture.cache_file.read_bytes()
        (self.fixture.fixture / "constituents.json").write_text(
            "x" * (self.ttl("MAX_RESPONSE_BYTES") + 1)
        )
        payload, _ = self.fixture.run(extra_args=("--force-refresh",), env=env)
        self.assertEqual(payload["state"], "stale")
        self.assertEqual(payload["error"], "constituents_failed")
        self.assertEqual(self.fixture.cache_file.read_bytes(), original)

    def test_terminal_transition_fetches_final_counts_instead_of_freezing_active_counts(self) -> None:
        self.fixture.run()
        self.fixture.set_gate(finished=True)
        (self.fixture.fixture / "constituents.json").write_text(
            '[{"finished":true,"buildstatus":0}]'
        )
        self.fixture.clear_requests()
        payload, _ = self.fixture.run(extra_args=("--force-refresh",))
        self.assertEqual(payload["state"], "paused")
        gate = json.loads(self.fixture.cache_file.read_text())["entry"]["gate"]
        self.assertEqual((gate["total"], gate["pending"]), (1, 0))
        self.assertTrue(any(url.endswith("/constituents") for _, _, url in self.fixture.requests()))

    def test_warm_cache_jq_process_budget(self) -> None:
        self.fixture.run()
        real_jq = shutil.which("jq")
        self.assertIsNotNone(real_jq)
        counter = self.fixture.bin / "jq-count"
        wrapper = self.fixture.bin / "jq"
        wrapper.write_text(
            f'#!/usr/bin/env bash\nprintf "call\\n" >> "{counter}"\n'
            f'exec "{real_jq}" "$@"\n'
        )
        wrapper.chmod(0o755)
        self.fixture.clear_requests()
        payload, _ = self.fixture.run()
        self.assertIs(payload["stale"], False)
        self.assertLessEqual(len(counter.read_text().splitlines()), 10)
        self.assertEqual(self.fixture.requests(), [])

    def test_field_batching_cannot_turn_embedded_nuls_into_status_fields(self) -> None:
        self.fixture.run()
        cache = json.loads(self.fixture.cache_file.read_text())
        cache["entry"]["gate"]["nixname"] = "name\0.candidate.published\0true"
        self.fixture.cache_file.write_text(json.dumps(cache))
        for _ in range(2):
            payload, _ = self.fixture.run()
            self.assertEqual(payload["state"], "running")
            self.assertNotEqual(payload["text"], "Launched")
            self.assertEqual(self.blockers(payload), (0, 4, 10))
        cache = json.loads(self.fixture.cache_file.read_text())
        self.assertFalse(cache["entry"]["candidate"]["published"])

    def test_malformed_constituents_preserve_coherent_snapshot(self) -> None:
        known, _ = self.fixture.run()
        original = self.fixture.cache_file.read_bytes()
        for body in ("", "<html>unavailable</html>", "{}", '{"x":{}}',
                     "[]\n[]", "[null]", "[1]", "[{}]",
                     '[{"finished":"yes","buildstatus":0}]',
                     '[{"finished":true}]',
                     '[{"finished":1,"buildstatus":-1}]',
                     '[{"finished":1,"buildstatus":0.5}]',
                     '[{"finished":1,"buildstatus":1e30}]',
                     '[{"finished":false,"buildstatus":"ok"}]'):
            with self.subTest(body=body):
                (self.fixture.fixture / "constituents.json").write_text(body)
                payload, _ = self.fixture.run(extra_args=("--force-refresh",))
                self.assertEqual(payload["state"], "stale")
                self.assertEqual(payload["text"], known["text"])
                self.assertIn(payload["error"], ("constituents_failed", "constituents_invalid"))
                self.assertEqual(self.fixture.cache_file.read_bytes(), original)
                self.fixture.cache_file.unlink()
                cold, _ = self.fixture.run()
                self.assertEqual(cold["state"], "error")
                self.fixture.cache_file.write_bytes(original)

    def test_terminal_missing_constituents_back_off_cap_and_allow_manual_repair(self) -> None:
        self.fixture.set_gate(finished=True)
        data = self.fixture.fixture / "constituents.json"
        valid = data.read_text()
        data.write_text('{}')
        interval = self.ttl("HOT_CONSTITUENTS_TTL_SECONDS")
        cap = self.ttl("TERMINAL_CONSTITUENTS_MAX_ATTEMPTS")
        for attempt in range(cap + 1):
            self.fixture.set_now(START_TIME + attempt * interval)
            self.fixture.clear_requests()
            payload, _ = self.fixture.run()
            self.assertEqual(payload["state"], "paused")
            cache = json.loads(self.fixture.cache_file.read_text())["entry"]["gate"]
            self.assertEqual(cache.get("constituentsCheckedAt", 0), 0)
            self.assertNotIn("total", cache)
            self.assertEqual(cache["constituentsAttempts"], min(attempt + 1, cap))
            requested = any(url.endswith("/constituents") for _, _, url in self.fixture.requests())
            self.assertEqual(requested, attempt < cap)
            self.fixture.clear_requests()
            self.fixture.run()
            self.assertFalse(any(url.endswith("/constituents") for _, _, url in self.fixture.requests()))
        data.write_text(valid)
        payload, _ = self.fixture.run(extra_args=("--force-refresh",))
        self.assertEqual(payload["state"], "paused")
        cache = json.loads(self.fixture.cache_file.read_text())["entry"]["gate"]
        self.assertEqual(cache["total"], 10)
        self.assertGreater(cache["constituentsCheckedAt"], 0)
        # Valid non-empty counts read after the gate finished are final for
        # automatic polls; a user refresh still rereads them.
        self.fixture.clear_requests()
        self.fixture.set_now(START_TIME + (cap + 1) * interval)
        self.fixture.run()
        self.assertFalse(any(url.endswith("/constituents") for _, _, url in self.fixture.requests()))
        self.fixture.clear_requests()
        self.fixture.run(extra_args=("--force-refresh",))
        self.assertTrue(any(url.endswith("/constituents") for _, _, url in self.fixture.requests()))

    def cached_gate(self) -> dict[str, object]:
        return json.loads(self.fixture.cache_file.read_text())["entry"]["gate"]

    def urls(self) -> list[str]:
        return [url for _, _, url in self.fixture.requests()]

    GATE_URL = f"https://hydra.nixos.org/eval/{EVAL_ID}/job/tested"
    CONSTITUENTS_URL = "https://hydra.nixos.org/build/9191/constituents"
    EVAL_URL = f"https://hydra.nixos.org/eval/{EVAL_ID}"

    def test_empty_finished_gate_constituents_are_not_final(self) -> None:
        """H-1: `[]` must not freeze `0 / 0` for a finished gate."""
        self.fixture.set_gate(finished=True)
        data = self.fixture.fixture / "constituents.json"
        valid = data.read_text()
        data.write_text("[]\n")
        self.fixture.run()
        self.assertEqual(self.cached_gate()["total"], 0)

        # The reviewer's repair: restore the members, then a user refresh.
        data.write_text(valid)
        self.fixture.clear_requests()
        payload, _ = self.fixture.run(extra_args=("--force-refresh",))
        self.assertIn(self.CONSTITUENTS_URL, self.urls())
        self.assertEqual(self.cached_gate()["total"], 10)
        self.assertEqual(self.blockers(payload), (0, 4, 10))

    def test_empty_finished_gate_constituents_retry_automatically(self) -> None:
        self.fixture.set_gate(finished=True)
        data = self.fixture.fixture / "constituents.json"
        valid = data.read_text()
        data.write_text("[]\n")
        self.fixture.run()
        self.assertEqual(self.cached_gate().get("constituentsAttempts"), 1)
        data.write_text(valid)
        interval = self.ttl("HOT_CONSTITUENTS_TTL_SECONDS")
        self.fixture.clear_requests()
        self.fixture.set_now(START_TIME + interval - 1)
        self.fixture.run()
        self.assertNotIn(self.CONSTITUENTS_URL, self.urls())
        self.fixture.set_now(START_TIME + interval)
        self.fixture.run()
        self.assertIn(self.CONSTITUENTS_URL, self.urls())
        gate = self.cached_gate()
        self.assertEqual(gate["total"], 10)
        self.assertNotIn("constituentsAttempts", gate)

    def test_restarted_finished_gate_is_reread_on_user_refresh(self) -> None:
        """H-1: Hydra can restart a finished build under the same id."""
        self.fixture.set_gate(finished=True, buildstatus=1)
        failed, _ = self.fixture.run()
        self.assertEqual(failed["state"], "paused")
        self.assertEqual(failed["presentationState"], "stalled")
        self.assertEqual(self.cached_gate()["status"], "Failed")

        self.fixture.set_gate(finished=False)
        self.fixture.clear_requests()
        refreshed, _ = self.fixture.run(extra_args=("--force-refresh",))
        urls = self.urls()
        for url in (self.GATE_URL, self.CONSTITUENTS_URL, self.EVAL_URL):
            self.assertEqual(urls.count(url), 1, urls)
        gate = self.cached_gate()
        self.assertEqual(
            (gate["finished"], gate["status"], gate["terminal"]), (0, "Running", False)
        )
        self.assertEqual(refreshed["state"], "running")
        self.assertEqual(refreshed["presentationState"], "running")
        self.assertIs(refreshed["stale"], False)

    def test_finished_gate_revalidation_is_spaced_and_capped(self) -> None:
        self.fixture.set_gate(finished=True, buildstatus=1)
        self.fixture.run()
        base = self.ttl("TERMINAL_GATE_REVALIDATION_SECONDS")
        cap = self.ttl("TERMINAL_GATE_MAX_REVALIDATIONS")
        self.assertLessEqual(cap, 3)
        self.assertGreaterEqual(base, 7200)
        due = START_TIME
        for index in range(cap):
            due += base << index
            self.fixture.clear_requests()
            self.fixture.set_now(due - 1)
            self.fixture.run()
            self.assertNotIn(self.GATE_URL, self.urls())
            self.fixture.set_now(due)
            payload, _ = self.fixture.run()
            self.assertEqual(self.urls().count(self.GATE_URL), 1)
            # An unchanged finished gate does not reread its final counts.
            self.assertNotIn(self.CONSTITUENTS_URL, self.urls())
            self.assertEqual(payload["state"], "paused")
            self.assertEqual(self.cached_gate()["revalidationAttempts"], index + 1)
        self.fixture.clear_requests()
        self.fixture.set_now(due + (base << cap) * 4)
        self.fixture.run()
        self.assertNotIn(self.GATE_URL, self.urls())

    def test_failed_finished_gate_rechecks_are_spaced_and_capped(self) -> None:
        """A failed recheck counts as an attempt; it does not repeat every poll."""
        self.fixture.set_gate(finished=True, buildstatus=1)
        known, _ = self.fixture.run()
        failing = self.fixture.environment(HYDRA_FAKE_FAIL_PATTERN="/job/tested")
        base = self.ttl("TERMINAL_GATE_REVALIDATION_SECONDS")
        cap = self.ttl("TERMINAL_GATE_MAX_REVALIDATIONS")

        # The reviewer's probe: five polls a minute apart once a recheck is due.
        due = START_TIME + base
        self.fixture.clear_requests()
        for minute in range(5):
            self.fixture.set_now(due + 60 * minute)
            payload, _ = self.fixture.run(env=failing)
            self.assertEqual(payload["facts"], known["facts"])
            if minute == 0:
                self.assertEqual((payload["state"], payload["error"]), ("stale", "gate_failed"))
        self.assertEqual(self.urls().count(self.GATE_URL), 1, self.urls())
        gate = self.cached_gate()
        self.assertEqual(gate["revalidationAttempts"], 1)
        self.assertEqual(gate["revalidationAttemptedAt"], due)
        self.assertEqual(gate["checkedAt"], START_TIME)

        # Later failed attempts keep the doubling spacing and the cap.
        for attempt in range(1, cap):
            due += base << attempt
            self.fixture.clear_requests()
            self.fixture.set_now(due - 1)
            self.fixture.run(env=failing)
            self.assertNotIn(self.GATE_URL, self.urls())
            self.fixture.set_now(due)
            self.fixture.run(env=failing)
            self.assertEqual(self.urls().count(self.GATE_URL), 1)
            self.assertEqual(self.cached_gate()["revalidationAttempts"], attempt + 1)
        self.fixture.clear_requests()
        self.fixture.set_now(due + (base << cap) * 4)
        self.fixture.run(env=failing)
        self.assertNotIn(self.GATE_URL, self.urls())

        # A user refresh can still recheck after the cap.
        self.fixture.clear_requests()
        refreshed, _ = self.fixture.run(extra_args=("--force-refresh",))
        self.assertEqual(self.urls().count(self.GATE_URL), 1)
        self.assertIs(refreshed["stale"], False)

    def test_clock_correction_does_not_spend_failed_rechecks_at_once(self) -> None:
        """H3-1: a future checkedAt must not make every failed recheck due."""
        self.fixture.set_gate(finished=True, buildstatus=1)
        self.fixture.run()
        failing = self.fixture.environment(HYDRA_FAKE_FAIL_PATTERN="/job/tested")
        base = self.ttl("TERMINAL_GATE_REVALIDATION_SECONDS")
        cap = self.ttl("TERMINAL_GATE_MAX_REVALIDATIONS")

        # The reviewer's probe: the clock is corrected back one hour, then
        # four polls a minute apart while the gate request fails.
        corrected = START_TIME - 3600
        requests = []
        for minute in range(4):
            self.fixture.clear_requests()
            self.fixture.set_now(corrected + 60 * minute)
            self.fixture.run(env=failing)
            requests.append(self.urls().count(self.GATE_URL))
        self.assertEqual(requests, [1, 0, 0, 0])
        gate = self.cached_gate()
        self.assertEqual(gate["revalidationAttempts"], 1)
        self.assertEqual(gate["revalidationAttemptedAt"], corrected)
        self.assertEqual(gate["checkedAt"], START_TIME)

        # Later attempts keep the doubling spacing from the corrected clock.
        due = corrected
        for attempt in range(1, cap):
            due += base << attempt
            self.fixture.clear_requests()
            self.fixture.set_now(due - 1)
            self.fixture.run(env=failing)
            self.assertNotIn(self.GATE_URL, self.urls())
            self.fixture.set_now(due)
            self.fixture.run(env=failing)
            self.assertEqual(self.urls().count(self.GATE_URL), 1)
            self.assertEqual(self.cached_gate()["revalidationAttempts"], attempt + 1)

    def test_attempt_dated_in_the_future_is_reanchored_not_repeated(self) -> None:
        self.fixture.set_gate(finished=True, buildstatus=1)
        self.fixture.run()
        failing = self.fixture.environment(HYDRA_FAKE_FAIL_PATTERN="/job/tested")
        base = self.ttl("TERMINAL_GATE_REVALIDATION_SECONDS")
        attempted = START_TIME + base
        self.fixture.set_now(attempted)
        self.fixture.run(env=failing)
        self.assertEqual(self.cached_gate()["revalidationAttemptedAt"], attempted)

        # The clock moves back after that attempt: wait a full interval from
        # the corrected time instead of retrying at once or after catching up.
        corrected = attempted - 3600
        self.fixture.clear_requests()
        self.fixture.set_now(corrected)
        self.fixture.run(env=failing)
        self.assertNotIn(self.GATE_URL, self.urls())
        gate = self.cached_gate()
        self.assertEqual((gate["revalidationAttempts"], gate["revalidationAttemptedAt"]), (1, corrected))
        self.fixture.set_now(corrected + (base << 1) - 1)
        self.fixture.run(env=failing)
        self.assertNotIn(self.GATE_URL, self.urls())
        self.fixture.set_now(corrected + (base << 1))
        self.fixture.run(env=failing)
        self.assertEqual(self.urls().count(self.GATE_URL), 1)

    def test_user_refresh_of_a_finished_gate_spaces_the_next_recheck(self) -> None:
        self.fixture.set_gate(finished=True, buildstatus=1)
        self.fixture.run()
        base = self.ttl("TERMINAL_GATE_REVALIDATION_SECONDS")
        self.fixture.set_now(START_TIME + base)
        self.fixture.run()
        self.assertEqual(self.cached_gate()["revalidationAttempts"], 1)
        refreshed = START_TIME + base + 3 * 3600
        self.fixture.set_now(refreshed)
        self.fixture.run(extra_args=("--force-refresh",))
        gate = self.cached_gate()
        self.assertEqual((gate["revalidationAttempts"], gate["revalidationAttemptedAt"]), (1, refreshed))
        self.fixture.clear_requests()
        self.fixture.set_now(refreshed + (base << 1) - 1)
        self.fixture.run()
        self.assertNotIn(self.GATE_URL, self.urls())
        self.fixture.set_now(refreshed + (base << 1))
        self.fixture.run()
        self.assertEqual(self.urls().count(self.GATE_URL), 1)

    def test_constituent_attempt_dated_in_the_future_is_reanchored(self) -> None:
        self.fixture.set_gate(finished=True)
        (self.fixture.fixture / "constituents.json").write_text("{}")
        self.fixture.run()
        self.assertEqual(self.cached_gate()["constituentsAttempts"], 1)
        interval = self.ttl("HOT_CONSTITUENTS_TTL_SECONDS")
        corrected = START_TIME - 3600
        self.fixture.clear_requests()
        self.fixture.set_now(corrected)
        self.fixture.run()
        self.assertNotIn(self.CONSTITUENTS_URL, self.urls())
        gate = self.cached_gate()
        self.assertEqual((gate["constituentsAttempts"], gate["constituentsAttemptedAt"]), (1, corrected))
        self.fixture.set_now(corrected + interval)
        self.fixture.run()
        self.assertIn(self.CONSTITUENTS_URL, self.urls())
        self.assertEqual(self.cached_gate()["constituentsAttempts"], 2)

    def test_restarted_finished_gate_is_detected_by_revalidation(self) -> None:
        self.fixture.set_gate(finished=True, buildstatus=1)
        self.fixture.run()
        self.fixture.set_gate(finished=False)
        self.fixture.clear_requests()
        # The first recheck of a finished gate is due two hours after it.
        self.fixture.set_now(START_TIME + 7200)
        payload, _ = self.fixture.run()
        urls = self.urls()
        for url in (self.GATE_URL, self.CONSTITUENTS_URL, self.EVAL_URL):
            self.assertEqual(urls.count(url), 1, urls)
        self.assertEqual(payload["state"], "running")
        self.assertFalse(self.cached_gate()["terminal"])
        self.assertNotIn("revalidationAttempts", self.cached_gate())
        self.assertNotIn("revalidationAttemptedAt", self.cached_gate())

    def test_previous_cache_schema_is_refetched_without_reusing_poisoned_counts(self) -> None:
        self.fixture.set_gate(finished=True)
        self.fixture.run()
        old = json.loads(self.fixture.cache_file.read_text())
        old["schema"] = 2
        old["entry"]["gate"]["total"] = 1
        self.fixture.cache_file.write_text(json.dumps(old))
        offline, _ = self.fixture.run(env=self.fixture.environment(HYDRA_FAKE_FAIL_PATTERN="https://"))
        self.assertEqual(offline["state"], "error")
        self.assertEqual(json.loads(self.fixture.cache_file.read_text()), old)
        repaired, _ = self.fixture.run()
        self.assertEqual(repaired["state"], "paused")
        new = json.loads(self.fixture.cache_file.read_text())
        self.assertEqual(new["schema"], 3)
        self.assertEqual(new["entry"]["gate"]["total"], 10)

    def test_boolean_finished_values_follow_hydra_openapi_shape(self) -> None:
        gate = {
            "id": 9191,
            "finished": True,
            "buildstatus": 0,
            "starttime": 1_699_999_000,
            "nixname": f"nixos-system-test.{EVAL_REVISION[:12]}",
        }
        (self.fixture.fixture / "gate.json").write_text(
            json.dumps(gate) + "\n", encoding="utf-8"
        )
        (self.fixture.fixture / "constituents.json").write_text(
            json.dumps(
                [
                    {"finished": True, "buildstatus": 0},
                    {"finished": False, "buildstatus": 0},
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        payload, _ = self.fixture.run()
        self.assertEqual(payload["state"], "paused")
        self.assertEqual(self.blockers(payload), (0, 1, 2))

    def test_missing_gate_job_keeps_eval_progress_visible(self) -> None:
        payload, _ = self.fixture.run(
            env=self.fixture.environment(
                HYDRA_FAKE_404_PATTERN=f"/eval/{EVAL_ID}/job/tested"
            )
        )
        self.assertEqual(payload["state"], "running")
        self.assertEqual(payload["presentationState"], "running")
        self.assertIs(payload["stale"], False)
        self.assertEqual(payload["facts"]["detail"], "gate_unresolved")
        self.assertEqual(payload["facts"]["gateStatus"], "queued")
        self.assertNotIn(
            "https://hydra.nixos.org/build/9191/constituents",
            [row[2] for row in self.fixture.requests()],
        )

    def test_bad_cache_inputs_are_discarded_and_replaced_atomically(self) -> None:
        bad_inputs = {
            "corrupt": b"this is not JSON",
            "truncated": b'{"schema":2,"entry":',
            "oversized": b"x" * 65_537,
            "old schema": b'{"schema":1,"channelKey":"x","entry":{}}',
        }
        for label, body in bad_inputs.items():
            with self.subTest(label=label):
                self.fixture.cache_file.parent.mkdir(parents=True, exist_ok=True)
                self.fixture.cache_file.write_bytes(body)
                self.fixture.clear_requests()
                payload, _ = self.fixture.run()
                self.assertEqual(payload["state"], "running")
                self.assertEqual(len(self.fixture.requests()), 5)
                replacement = json.loads(
                    self.fixture.cache_file.read_text(encoding="utf-8")
                )
                self.assertEqual(replacement["schema"], 3)
                self.assertLessEqual(self.fixture.cache_file.stat().st_size, 65_536)
                self.assertEqual(
                    list(self.fixture.cache_file.parent.glob("state.json.tmp.*")), []
                )

    def test_unwritable_cache_directory_fails_open(self) -> None:
        directory = self.fixture.cache_file.parent
        directory.mkdir(parents=True)
        directory.chmod(stat.S_IRUSR | stat.S_IXUSR)
        try:
            payload, completed = self.fixture.run()
        finally:
            directory.chmod(stat.S_IRWXU)
        self.assertEqual(completed.returncode, 0)
        self.assertNotIn("Permission denied", completed.stderr)
        self.assertEqual(payload["state"], "running")
        self.assertEqual(len(self.fixture.requests()), 5)
        self.assertFalse(self.fixture.cache_file.exists())

    def test_refresh_failure_serves_last_known_payload_as_stale(self) -> None:
        known, _ = self.fixture.run()
        self.fixture.clear_requests()
        age = self.ttl("PROGRESS_TTL_SECONDS") + 1
        self.fixture.set_now(START_TIME + age)
        stale, _ = self.fixture.run(
            env=self.fixture.environment(HYDRA_FAKE_FAIL_PATTERN=f"/eval/{EVAL_ID}")
        )
        self.assertEqual(stale["state"], "stale")
        self.assertEqual(stale["presentationState"], known["presentationState"])
        self.assertIs(stale["stale"], True)
        self.assertGreaterEqual(int(stale["staleAgeSeconds"]), age)
        for key in ("text", "icon", "iconColor", "textColor", "url", "channel"):
            self.assertEqual(stale[key], known[key], key)
        self.assertEqual(stale["facts"], known["facts"])
        self.assertEqual(stale["error"], "eval_progress_failed")
        self.assertEqual(len(self.fixture.requests()), 1)

    def start_paused_follower(self) -> tuple[subprocess.Popen[str], Path]:
        """Start a caller that pauses just before its first `flock -n`.

        The shim then delegates to the real flock, so descriptor 9 and the
        kernel lock behave exactly as in production.
        """
        real_flock = shutil.which("flock")
        assert real_flock is not None
        shim_dir = self.fixture.root / "pause-bin"
        shim_dir.mkdir()
        paused = self.fixture.root / "follower-paused"
        release = self.fixture.root / "follower-release"
        shim = shim_dir / "flock"
        shim.write_text(
            "#!/usr/bin/env bash\n"
            f'if [[ "${{1:-}}" == -n && ! -e "{paused}" ]]; then\n'
            f'  : > "{paused}"\n'
            f'  while [[ ! -e "{release}" ]]; do sleep 0.02; done\n'
            "fi\n"
            f'exec "{real_flock}" "$@"\n'
        )
        shim.chmod(0o755)
        env = self.fixture.environment()
        env["PATH"] = f"{shim_dir}:{env['PATH']}"
        follower = subprocess.Popen(
            [str(HELPER), "--channel", "nixos-unstable"],
            cwd=REPOSITORY,
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        deadline = time.monotonic() + 15
        while not paused.exists():
            if follower.poll() is not None or time.monotonic() > deadline:
                follower.kill()
                follower.communicate()
                self.fail("follower did not reach its lock attempt")
            time.sleep(0.02)
        return follower, release

    @staticmethod
    def finish_follower(follower: subprocess.Popen[str], release: Path) -> dict[str, object]:
        release.touch()
        try:
            stdout, stderr = follower.communicate(timeout=20)
        except subprocess.TimeoutExpired:
            follower.kill()
            follower.communicate()
            raise
        assert follower.returncode == 0, stderr
        return json.loads(stdout.strip().splitlines()[-1])

    def test_fast_lock_handoff_does_not_roll_back_a_publication(self) -> None:
        """H-2: a caller must reread after `flock -n`, not use a pre-lock copy."""
        self.fixture.run()
        self.fixture.set_published(True)
        follower, release = self.start_paused_follower()
        winner, _ = self.fixture.run(extra_args=("--force-refresh",))
        self.assertEqual(winner["text"], "Launched")
        self.fixture.clear_requests()
        result = self.finish_follower(follower, release)
        self.assertEqual(result["text"], "Launched")
        self.assertEqual(self.fixture.requests(), [])
        entry = json.loads(self.fixture.cache_file.read_text())["entry"]
        self.assertEqual(entry["channel"]["revision"], EVAL_REVISION)
        self.assertIs(entry["candidate"]["published"], True)

    def test_fast_lock_handoff_does_not_repeat_the_winners_requests(self) -> None:
        self.fixture.run()
        self.fixture.set_now(START_TIME + self.ttl("PROGRESS_TTL_SECONDS") + 1)
        follower, release = self.start_paused_follower()
        self.fixture.run()
        self.assertEqual(
            [url for _, _, url in self.fixture.requests()][-1:],
            [f"https://hydra.nixos.org/eval/{EVAL_ID}"],
        )
        self.fixture.clear_requests()
        result = self.finish_follower(follower, release)
        self.assertIs(result["stale"], False)
        self.assertEqual(self.fixture.requests(), [])

    def test_outer_deadline_leaves_no_request_or_lock_behind(self) -> None:
        """H-4: the service's GNU timeout must end every request it started."""
        started = subprocess.Popen(
            ["timeout", "0.5s", str(HELPER), "--channel", "nixos-unstable"],
            cwd=REPOSITORY,
            env=self.fixture.environment(HYDRA_FAKE_DELAY="5"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        try:
            self.assertEqual(started.wait(timeout=10), 124)
            self.assertEqual(len(self.fixture.requests()), 1)
            self.assertEqual(wait_for_empty_session(started.pid, 2), [])
            self.assertTrue(lock_is_free(self.fixture.lock_file))
        finally:
            kill_session(started.pid)

    def test_helper_deadline_bounds_slow_requests(self) -> None:
        """H-4: without any outer timeout the helper still stops on time."""
        begin = time.monotonic()
        started = subprocess.Popen(
            [str(HELPER), "--channel", "nixos-unstable", "--deadline-seconds", "2"],
            cwd=REPOSITORY,
            env=self.fixture.environment(HYDRA_FAKE_DELAY="30"),
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        try:
            stdout, _ = started.communicate(timeout=20)
            elapsed = time.monotonic() - begin
            self.assertLess(elapsed, 5)
            payload = json.loads(stdout.strip().splitlines()[-1])
            self.assertEqual(payload["state"], "error")
            self.assertEqual(len(self.fixture.requests()), 1)
            self.assertEqual(wait_for_empty_session(started.pid, 2), [])
            self.assertTrue(lock_is_free(self.fixture.lock_file))
        finally:
            kill_session(started.pid)

    def test_helper_stops_when_its_parent_exits(self) -> None:
        """H-4: an orphaned helper makes no further requests and frees the lock."""
        parent = subprocess.Popen(
            ["bash", "-c", '"$0" --channel nixos-unstable >/dev/null 2>&1 & echo "$!"; wait', str(HELPER)],
            cwd=REPOSITORY,
            env=self.fixture.environment(HYDRA_FAKE_DELAY="1.5"),
            text=True,
            stdout=subprocess.PIPE,
            start_new_session=True,
        )
        try:
            assert parent.stdout is not None
            helper = Path(f"/proc/{int(parent.stdout.readline())}")
            deadline = time.monotonic() + 10
            while not self.fixture.requests() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(len(self.fixture.requests()), 1)
            parent.kill()
            parent.wait(timeout=5)
            deadline = time.monotonic() + 15
            while helper.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertFalse(helper.exists(), "orphaned helper kept running")
            self.assertEqual(len(self.fixture.requests()), 1, self.fixture.requests())
            self.assertEqual(wait_for_empty_session(parent.pid, 2), [])
            self.assertTrue(lock_is_free(self.fixture.lock_file))
            self.assertFalse(self.fixture.cache_file.exists())
        finally:
            parent.stdout.close()
            kill_session(parent.pid)

    def test_an_invalid_argument_yields_the_error_json(self) -> None:
        """Option-like names and values reach the error JSON, not jq's own parser."""
        for args in (
            ("--parent-pid", "abc"),
            ("--parent-pid", "--deadline-seconds"),
            ("--parent-pid",),
            ("--deadline-seconds",),
            ("--bogus",),
        ):
            with self.subTest(args=args):
                payload, completed = self.fixture.run(extra_args=args)
                self.assertEqual(completed.returncode, 0)
                self.assertEqual(payload["state"], "error")
                self.assertEqual(payload["error"], "invalid_argument")
                self.assertEqual(payload["errorParams"], {"option": args[0]})
                self.assertEqual(completed.stderr, "")
                self.assertEqual(self.fixture.requests(), [])

    def error_param_snippet(self) -> str:
        """The helper's placeholder plumbing and fail_json, cut out as bash source."""
        text = HELPER.read_text(encoding="utf-8")
        plumbing = text[text.index("readonly JQ_ERROR_PARAMS"):text.index("emit_without_jq()")]
        start = text.index("fail_json() {")
        fail_json = text[start:text.index("\n}\n", start) + 3]
        return "stalled_icon=i stalled_color=c channel=ch\n" + plumbing + fail_json

    def run_error_snippet(self, body: str) -> str:
        completed = subprocess.run(
            ["bash", "-c", self.error_param_snippet() + "\n" + body],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20, check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stderr, "")
        return completed.stdout.strip()

    def test_error_placeholders_are_values_even_when_odd(self) -> None:
        """A NAME without a VALUE is "", and no value is ever a jq option."""
        for call, want in (
            ("fail_json k name", {"name": ""}),
            ("fail_json k name ''", {"name": ""}),
            ("fail_json k name --bogus", {"name": "--bogus"}),
            ("fail_json k a 1 b", {"a": "1", "b": ""}),
            ("fail_json k", {}),
        ):
            with self.subTest(call=call):
                payload = json.loads(self.run_error_snippet(call))
                self.assertEqual(payload["errorParams"], want)
                self.assertEqual(payload["error"], "k")

    def test_render_status_reads_its_placeholders_like_fail_json(self) -> None:
        """Both paths share one reader, so hostile values cannot reach jq's parser."""
        out = self.run_error_snippet(
            'build_error_param_args channel --bogus project; '
            "jq -cn --arg x 1 \"${error_param_args[@]}\" \"$JQ_ERROR_PARAMS\"' error_params'"
        )
        self.assertEqual(json.loads(out), {"channel": "--bogus", "project": ""})
        text = HELPER.read_text(encoding="utf-8")
        render = text[text.index("render_status() {"):text.index("handle_refresh_failure() {")]
        self.assertNotIn("--args", render)

    def test_requests_identify_the_plugin_and_its_version(self) -> None:
        """Every request says hydra-update-examiner/<plugin.toml version> and the source link, nothing else."""
        version = re.search(
            r'^version = "([^"]+)"$', (PLUGIN / "plugin.toml").read_text(), re.MULTILINE
        )
        assert version is not None
        self.fixture.run()
        requests = self.fixture.requests()
        self.assertGreaterEqual(len(requests), 3)
        self.assertEqual(
            self.fixture.user_agents(),
            [
                f"User-Agent: hydra-update-examiner/{version.group(1)}"
                " (+https://github.com/Go08er/goober-noctalia-plugins-v5)"
            ]
            * len(requests),
        )

    def test_clearing_the_requests_clears_their_user_agents_too(self) -> None:
        self.fixture.run()
        self.assertTrue(self.fixture.requests())
        self.assertEqual(len(self.fixture.user_agents()), len(self.fixture.requests()))
        self.fixture.clear_requests()
        self.assertEqual(self.fixture.requests(), [])
        self.assertEqual(self.fixture.user_agents(), [])
        self.fixture.run(extra_args=("--force-refresh",))
        self.assertEqual(len(self.fixture.user_agents()), len(self.fixture.requests()))

    def user_agent_through(self, helper: Path) -> set[str]:
        self.fixture.clear_requests()
        _, completed = self.fixture.run(helper=helper, extra_args=("--force-refresh",))
        self.last_stderr = completed.stderr
        agents = set(self.fixture.user_agents())
        self.assertTrue(self.fixture.requests())
        return agents

    def test_an_orphaned_helper_makes_no_further_request_within_a_stage(self) -> None:
        """Stable-alias discovery asks for several candidates in a row.

        The parent dies during the second request. The stage-boundary check
        is not reached before the next candidate, so only the check made
        before each request keeps it from asking again.
        """
        # No candidate is in the listing, so each one is asked for in turn.
        self.fixture.set_channel_listing()
        parent = subprocess.Popen(
            ["bash", "-c", '"$0" --channel nixos-stable >/dev/null 2>&1 & echo "$!"; wait', str(HELPER)],
            cwd=REPOSITORY,
            env=self.fixture.environment(HYDRA_FAKE_DELAY="1.5", HYDRA_FAKE_FAIL_PATTERN="git-revision"),
            text=True,
            stdout=subprocess.PIPE,
            start_new_session=True,
        )
        try:
            assert parent.stdout is not None
            helper = Path(f"/proc/{int(parent.stdout.readline())}")
            deadline = time.monotonic() + 15
            while len(self.fixture.requests()) < 2 and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(len(self.fixture.requests()), 2, self.fixture.requests())
            parent.kill()
            parent.wait(timeout=5)
            deadline = time.monotonic() + 15
            while helper.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertFalse(helper.exists(), "orphaned helper kept running")
            self.assertEqual(len(self.fixture.requests()), 2, self.fixture.requests())
            self.assertTrue(lock_is_free(self.fixture.lock_file))
        finally:
            parent.stdout.close()
            kill_session(parent.pid)

    def test_a_symlinked_helper_reads_its_own_plugins_manifest(self) -> None:
        """The version comes from the real script's plugin, not from the link's neighbor."""
        version = re.search(
            r'^version = "([^"]+)"$', (PLUGIN / "plugin.toml").read_text(), re.MULTILINE
        )
        assert version is not None
        want = {
            f"User-Agent: hydra-update-examiner/{version.group(1)}"
            " (+https://github.com/Go08er/goober-noctalia-plugins-v5)"
        }
        other = self.fixture.root / "other"
        (other / "scripts").mkdir(parents=True)
        (other / "plugin.toml").write_text('version = "9.9.9"\n', encoding="utf-8")
        absolute = other / "scripts" / "absolute-link"
        absolute.symlink_to(HELPER)
        relative = other / "scripts" / "relative-link"
        relative.symlink_to(os.path.relpath(HELPER, relative.parent))
        chain = other / "scripts" / "chain-link"
        chain.symlink_to("absolute-link")
        for link in (absolute, relative, chain):
            with self.subTest(link=link.name):
                self.assertEqual(self.user_agent_through(link), want)

    def test_only_an_exact_version_line_names_a_version(self) -> None:
        """Anything but version = "x.y.z" alone on its line is left out, not guessed."""
        bare = {
            "User-Agent: hydra-update-examiner"
            " (+https://github.com/Go08er/goober-noctalia-plugins-v5)"
        }
        for name, manifest in (
            ("pre-release", 'version = "0.5.0-rc.1"\n'),
            ("no spaces", 'version="0.4.3"\n'),
            ("crlf", 'version = "0.4.3"\r\n'),
            ("comment", 'version = "0.4.3" # note\n'),
            ("space inside", 'version = "a b"\n'),
            ("two parts", 'version = "0.4"\n'),
            ("indented", ' version = "0.4.3"\n'),
            ("single quotes", "version = '0.4.3'\n"),
        ):
            with self.subTest(manifest=name):
                plugin = self.fixture.root / f"odd-{name.replace(' ', '-')}"
                (plugin / "scripts").mkdir(parents=True)
                copy = plugin / "scripts" / "hydra-channel-progress"
                shutil.copy(HELPER, copy)
                (plugin / "plugin.toml").write_bytes(manifest.encode())
                self.assertEqual(self.user_agent_through(copy), bare)
                self.assertEqual(self.last_stderr, "")

    def test_a_helper_without_its_manifest_sends_no_version(self) -> None:
        """No readable plugin.toml next to scripts/: the name and source only."""
        lone = self.fixture.root / "lone" / "scripts"
        lone.mkdir(parents=True)
        copy = lone / "hydra-channel-progress"
        shutil.copy(HELPER, copy)
        self.assertEqual(
            self.user_agent_through(copy),
            {"User-Agent: hydra-update-examiner"
             " (+https://github.com/Go08er/goober-noctalia-plugins-v5)"},
        )
        # Looking for the manifest must not leak "No such file" onto stderr.
        self.assertEqual(self.last_stderr, "")
        # A link to that copy follows it, and so reads the copy's manifest.
        (lone.parent / "plugin.toml").write_text('version = "9.9.9"\n', encoding="utf-8")
        elsewhere = self.fixture.root / "elsewhere" / "scripts"
        elsewhere.mkdir(parents=True)
        (elsewhere.parent / "plugin.toml").write_text('version = "8.8.8"\n', encoding="utf-8")
        link = elsewhere / "hydra-channel-progress"
        link.symlink_to(copy)
        self.assertEqual(
            self.user_agent_through(link),
            {"User-Agent: hydra-update-examiner/9.9.9"
             " (+https://github.com/Go08er/goober-noctalia-plugins-v5)"},
        )

    def test_a_busy_lock_serves_a_fresh_cache_as_success_and_an_old_one_as_in_progress(self) -> None:
        """What the service counts: fresh cache = ordinary result, old = refresh_in_progress."""
        self.fixture.run()  # seed the cache at START_TIME
        holder = subprocess.Popen(["flock", str(self.fixture.lock_file), "sleep", "30"])
        try:
            deadline = time.monotonic() + 5
            while lock_is_free(self.fixture.lock_file) and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertFalse(lock_is_free(self.fixture.lock_file), "the holder has no lock")
            self.fixture.clear_requests()
            self.fixture.set_now(START_TIME + 10)
            fresh, _ = self.fixture.run()
            self.assertFalse(fresh["stale"])
            self.assertEqual(fresh["error"], "")
            self.assertIn(fresh["state"], ("running", "close", "stalled", "launched"))
            self.fixture.set_now(START_TIME + 200)
            old, _ = self.fixture.run()
            self.assertEqual(old["state"], "stale")
            self.assertEqual(old["error"], "refresh_in_progress")
            self.assertEqual(self.fixture.requests(), [])
        finally:
            holder.terminate()
            holder.wait(timeout=5)

    def declared_dependencies(self) -> list[str]:
        manifest = tomllib.loads((PLUGIN / "plugin.toml").read_text(encoding="utf-8"))
        return list(manifest["dependencies"])

    def test_the_service_requires_exactly_the_declared_dependencies(self) -> None:
        """tr (or anything undeclared) must not come back as a hard requirement."""
        source = (PLUGIN / "service.luau").read_text(encoding="utf-8")
        block = re.search(r"local REQUIRED_COMMANDS = \{(.*?)\n\}", source, re.DOTALL)
        assert block is not None
        required = re.findall(r'"([^"]+)"', block.group(1))
        # xdg-open is only needed to open Hydra in a browser, and is checked there.
        declared = [name for name in self.declared_dependencies() if name != "xdg-open"]
        self.assertEqual(sorted(required), sorted(declared))
        self.assertNotIn("tr", required)

    def test_the_helper_checks_exactly_the_declared_commands(self) -> None:
        """Its own loop: the manifest minus bash (itself), jq (checked first) and xdg-open."""
        text = HELPER.read_text(encoding="utf-8")
        loop = re.search(r"^for cmd in ([a-z ]+); do$", text, re.MULTILINE)
        assert loop is not None
        checked = loop.group(1).split()
        declared = [
            name for name in self.declared_dependencies()
            if name not in ("bash", "jq", "xdg-open")
        ]
        self.assertEqual(sorted(checked), sorted(declared))
        self.assertIn("command -v jq", text)

    def test_the_helper_runs_with_only_the_declared_commands_on_its_path(self) -> None:
        """A PATH holding just the declared commands (plus the fake curl's own) is enough."""
        only = self.fixture.root / "only-declared"
        only.mkdir()
        # wc and sleep are used by the test's fake curl, not by the helper.
        wanted = [n for n in self.declared_dependencies() if n != "xdg-open"]
        for name in wanted + ["wc", "sleep"]:
            found = shutil.which(name) if name != "curl" else str(self.fixture.bin / "curl")
            self.assertIsNotNone(found, name)
            (only / name).symlink_to(found)
        env = self.fixture.environment()
        env["PATH"] = str(only)
        payload, completed = self.fixture.run(env=env, extra_args=("--force-refresh",))
        self.assertEqual(completed.stderr, "")
        self.assertNotEqual(payload["state"], "error", payload)
        self.assertTrue(self.fixture.requests())

    def test_a_helper_read_from_stdin_still_answers_without_a_version(self) -> None:
        """bash -s < helper has no script path: no version, but a normal answer."""
        self.fixture.clear_requests()
        for command in (["bash", "-s", "--", "--channel", "nixos-unstable", "--force-refresh"],):
            with HELPER.open("rb") as script:
                completed = subprocess.run(
                    command, stdin=script, cwd=REPOSITORY, env=self.fixture.environment(),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    timeout=20, check=False,
                )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(json.loads(completed.stdout.splitlines()[-1])["channel"], "nixos-unstable")
        self.assertTrue(self.fixture.requests())
        self.assertEqual(
            set(self.fixture.user_agents()),
            {"User-Agent: hydra-update-examiner"
             " (+https://github.com/Go08er/goober-noctalia-plugins-v5)"},
        )

    def test_malformed_eval_counts_use_the_stale_fallback(self) -> None:
        """H-5: HTML counts are bounded decimals, validated before arithmetic."""
        self.fixture.run()
        original = self.fixture.cache_file.read_bytes()
        page = self.fixture.fixture / "eval.html"
        valid = page.read_text()
        # The last value wraps to a negative total, which the old guard already
        # caught; it is kept as a control.
        for count in ("18446744073709551626", "1" * 300, "9223372036854775808"):
            with self.subTest(count=count[:24]):
                self.fixture.cache_file.write_bytes(original)
                page.write_text(valid.replace("Queued Jobs (10)", f"Queued Jobs ({count})"))
                payload, completed = self.fixture.run(extra_args=("--force-refresh",))
                self.assertEqual(payload["state"], "stale")
                self.assertIs(payload["stale"], True)
                self.assertEqual(payload["error"], "eval_counts_invalid")
                self.assertEqual(self.fixture.cache_file.read_bytes(), original)
                self.assertEqual(completed.stderr, "")

    def test_present_tab_with_an_invalid_token_is_not_an_absent_tab(self) -> None:
        """H2-1: only a missing tab counts 0; a present invalid token fails."""
        self.fixture.run()
        original = self.fixture.cache_file.read_bytes()
        page = self.fixture.fixture / "eval.html"
        valid = page.read_text()
        for token in ("-1", "NaN", "1e3", "8.5", "", "10 "):
            with self.subTest(token=token):
                self.fixture.cache_file.write_bytes(original)
                page.write_text(valid.replace("Queued Jobs (10)", f"Queued Jobs ({token})"))
                payload, completed = self.fixture.run(extra_args=("--force-refresh",))
                self.assertEqual(payload["state"], "stale")
                self.assertIs(payload["stale"], True)
                self.assertEqual(payload["error"], "eval_counts_invalid")
                self.assertEqual(self.fixture.cache_file.read_bytes(), original)
                self.assertEqual(completed.stderr, "")
        with self.subTest(token="unterminated"):
            self.fixture.cache_file.write_bytes(original)
            page.write_text(valid.replace("Queued Jobs (10)</li>", "Queued Jobs (10</li>"))
            payload, _ = self.fixture.run(extra_args=("--force-refresh",))
            self.assertEqual(payload["error"], "eval_counts_invalid")
            self.assertEqual(self.fixture.cache_file.read_bytes(), original)
        # Controls: a genuinely absent tab counts 0, and a valid count is fresh.
        for html, queued, total in (
            (valid.replace("<li>Queued Jobs (10)</li>", ""), 0, 90),
            (valid.replace("Queued Jobs (10)", "Queued Jobs (25)"), 25, 115),
        ):
            with self.subTest(queued=queued):
                self.fixture.cache_file.write_bytes(original)
                page.write_text(html)
                payload, completed = self.fixture.run(extra_args=("--force-refresh",))
                self.assertIs(payload["stale"], False)
                self.assertEqual(payload["error"], "")
                self.assertEqual(completed.stderr, "")
                progress = json.loads(self.fixture.cache_file.read_text())["entry"]["progress"]
                self.assertEqual((progress["queued"], progress["total"]), (queued, total))

    def test_tab_spacing_entities_and_duplicates(self) -> None:
        """H3-2: recognize spaced tabs; reject ambiguous or duplicate counts."""
        self.fixture.run()
        original = self.fixture.cache_file.read_bytes()
        page = self.fixture.fixture / "eval.html"
        valid = page.read_text()
        tab = "Queued Jobs (10)"
        fresh = {
            "two spaces": ("Queued Jobs  (10)", 10, 100),
            "nbsp": ("Queued Jobs&nbsp;(10)", 10, 100),
            "numeric nbsp": ("Queued Jobs&#160;(10)", 10, 100),
            "newline": ("Queued Jobs\n    (10)", 10, 100),
            "identical duplicate": ("Queued Jobs (10)</li><li>Queued Jobs (10)", 10, 100),
            "absent": (None, 0, 90),
            "longer label": ("Queued Jobs Extra (NaN)", 0, 90),
        }
        stale = {
            "two spaces": "Queued Jobs  (NaN)",
            "nbsp": "Queued Jobs&nbsp;(NaN)",
            "later invalid duplicate": "Queued Jobs (0)</li><li>Queued Jobs (NaN)",
            "different duplicates": "Queued Jobs (0)</li><li>Queued Jobs (10)",
            "no count": "Queued Jobs",
        }
        for label, (replacement, queued, total) in fresh.items():
            with self.subTest(fresh=label):
                self.fixture.cache_file.write_bytes(original)
                html = (valid.replace(f"<li>{tab}</li>", "") if replacement is None
                        else valid.replace(tab, replacement))
                page.write_text(html)
                payload, completed = self.fixture.run(extra_args=("--force-refresh",))
                self.assertIs(payload["stale"], False)
                self.assertEqual(completed.stderr, "")
                progress = json.loads(self.fixture.cache_file.read_text())["entry"]["progress"]
                self.assertEqual((progress["queued"], progress["total"]), (queued, total))
        for label, replacement in stale.items():
            with self.subTest(stale=label):
                self.fixture.cache_file.write_bytes(original)
                page.write_text(valid.replace(tab, replacement))
                payload, completed = self.fixture.run(extra_args=("--force-refresh",))
                self.assertEqual((payload["state"], payload["error"]), ("stale", "eval_counts_invalid"))
                self.assertEqual(self.fixture.cache_file.read_bytes(), original)
                self.assertEqual(completed.stderr, "")

    def test_eval_counts_are_decimal_and_valid_counts_stay_fresh(self) -> None:
        self.fixture.run()
        page = self.fixture.fixture / "eval.html"
        valid = page.read_text()
        for count, queued, total in (("08", 8, 98), ("25", 25, 115)):
            with self.subTest(count=count):
                page.write_text(valid.replace("Queued Jobs (10)", f"Queued Jobs ({count})"))
                payload, completed = self.fixture.run(extra_args=("--force-refresh",))
                self.assertIs(payload["stale"], False)
                self.assertEqual(payload["state"], "running")
                self.assertEqual(completed.stderr, "")
                progress = json.loads(self.fixture.cache_file.read_text())["entry"]["progress"]
                self.assertEqual((progress["queued"], progress["total"]), (queued, total))

    def test_malformed_eval_ids_use_the_stale_fallback(self) -> None:
        self.fixture.run()
        original = self.fixture.cache_file.read_bytes()
        for eval_id in ("0424242", "1" * 30):
            with self.subTest(eval_id=eval_id[:24]):
                self.fixture.cache_file.write_bytes(original)
                (self.fixture.fixture / "evals.html").write_text(
                    f'<a href="/eval/{eval_id}">latest evaluation</a>\n'
                )
                payload, completed = self.fixture.run(extra_args=("--force-refresh",))
                self.assertEqual(payload["state"], "stale")
                self.assertEqual(payload["error"], "candidate_unavailable")
                self.assertEqual(self.fixture.cache_file.read_bytes(), original)
                self.assertEqual(completed.stderr, "")

    def test_two_cold_callers_share_one_fetch(self) -> None:
        env = self.fixture.environment(HYDRA_FAKE_DELAY="0.08")
        command = [str(HELPER), "--channel", "nixos-unstable"]
        first = subprocess.Popen(
            command,
            cwd=REPOSITORY,
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        second = subprocess.Popen(
            command,
            cwd=REPOSITORY,
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        first_stdout, first_stderr = first.communicate(timeout=20)
        second_stdout, second_stderr = second.communicate(timeout=20)
        self.assertEqual(first.returncode, 0, first_stderr)
        self.assertEqual(second.returncode, 0, second_stderr)
        first_payload = json.loads(first_stdout.strip().splitlines()[-1])
        second_payload = json.loads(second_stdout.strip().splitlines()[-1])
        self.assertEqual(first_payload, second_payload)
        self.assertEqual(len(self.fixture.requests()), 5, self.fixture.requests())


class LiveComparatorTests(unittest.TestCase):
    """H-6: compare_live.py must judge parity by the suite's facts, offline."""

    def test_comparator_projection_matches_the_suite(self) -> None:
        fixture = FixtureRun()
        try:
            old, _ = fixture.run(fixture.baseline)
            new, _ = fixture.run()
        finally:
            fixture.close()
        self.assertIn("Left click refreshes", str(old["tooltip"]))
        self.assertEqual(compare_live.presentation(old), compare_live.presentation(new))
        self.assertEqual(compare_live.presentation(new), presentation_projection(new))
        self.assertEqual(compare_live.eval_identity(old), "nixos:unstable #424242")
        self.assertEqual(compare_live.eval_identity(new), "nixos:unstable #424242")

        # Readiness, identity, gate and blocker facts are still compared.
        for key in ("readiness", "detail", "evalId", "gateStatus", "gateFailed", "gateTotal"):
            with self.subTest(key=key):
                changed = dict(new, facts=dict(new["facts"], **{key: "changed"}))
                self.assertNotEqual(
                    compare_live.presentation(old), compare_live.presentation(changed)
                )


class HistorylessTests(unittest.TestCase):
    """The suite must run from a shallow clone or `git archive` export."""

    def test_vendored_baseline_is_the_historical_helper_blob(self) -> None:
        data = BASELINE.read_bytes()
        blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
        self.assertEqual(blob, BASELINE_BLOB)

    def test_parity_fixture_runs_without_git_history(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hydra-historyless-") as temporary:
            root = Path(temporary)
            export = root / "export"
            shutil.copytree(
                PLUGIN,
                export / PLUGIN.name,
                ignore=shutil.ignore_patterns("__pycache__"),
            )
            # Any Git use fails as it would in an export without history.
            tools = root / "bin"
            tools.mkdir()
            git = tools / "git"
            git.write_text("#!/bin/sh\necho 'fatal: not a git repository' >&2\nexit 128\n")
            git.chmod(0o755)
            env = os.environ.copy()
            env["PATH"] = f"{tools}:{env.get('PATH', '')}"
            env["GIT_CEILING_DIRECTORIES"] = str(root)
            completed = subprocess.run(
                [
                    "python3",
                    str(export / PLUGIN.name / "tests" / "test_request_budget.py"),
                    "RequestBudgetTests.test_cold_cache_and_immediate_reuse",
                    "RequestBudgetTests.test_presentation_matches_pre_refactor_helper",
                ],
                cwd=export,
                env=env,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=120,
                check=False,
            )
        self.assertEqual(completed.returncode, 0, completed.stdout)


class LuauHarness(unittest.TestCase):
    """Run a production Luau entry after a mock-host prefix."""

    def run_entry(self, entry: str, prefix: str, checks: str) -> str:
        runtime = discover_luau()
        if runtime is None:
            if os.environ.get("CI"):
                self.fail("standalone luau runtime is required in CI")
            self.skipTest("standalone luau runtime is not discoverable")
        source = (PLUGIN / entry).read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory(prefix="hydra-presentation-") as temporary:
            harness = Path(temporary) / f"{Path(entry).stem}_harness.luau"
            harness.write_text(
                textwrap.dedent(prefix)
                + "\n"
                + source
                + "\n"
                + textwrap.dedent(checks),
                encoding="utf-8",
            )
            completed = subprocess.run(
                [str(runtime), str(harness)],
                cwd=PLUGIN,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=15,
                check=False,
            )
        self.assertEqual(completed.returncode, 0, completed.stdout)
        return completed.stdout


SERVICE_HOST_PREFIX = r"""
    local wallNow = 1700000000
    local monotonicNow = 5000
    local os = { clock = if HAS_MONOTONIC then function() return monotonicNow end else nil }
    local launches = {}
    local runAsyncResult = true
    local decoded = {}
    local intervals = {}
    local stateValues = {}
    local stateWatchers = {}
    local config = {
        channel_preset = "nixos-unstable",
        refresh_interval_minutes = 60,
        close_threshold = 90,
    }
    local noctalia = {
        getConfig = function(key) return config[key] end,
        formatTime = function(pattern)
            if pattern == "%s" then return tostring(wallNow) end
            return "12:00:00"
        end,
        tr = function(key, _arguments) return key end,
        log = function(_message) end,
        setUpdateInterval = function(interval) table.insert(intervals, interval) end,
        string = { trim = function(value) return (string.gsub(value, "^%s*(.-)%s*$", "%1")) end },
        commandExists = function(_command) return true end,
        pluginDir = function() return "/fixture/plugin" end,
        fileExists = function(_path) return true end,
        notifyError = function(_title, _message) end,
        runAsync = function(command, callback, _timeout)
            table.insert(launches, { command = command, callback = callback })
            return runAsyncResult
        end,
        json = { decode = function(raw) return decoded[raw], nil end },
        state = {
            get = function(key) return stateValues[key] end,
            set = function(key, value)
                stateValues[key] = value
                if stateWatchers[key] ~= nil then stateWatchers[key](value) end
            end,
            watch = function(key, callback) stateWatchers[key] = callback end,
        },
    }
    decoded["running"] = {
        state = "running",
        presentationState = "running",
        pollState = "running",
        text = "73%",
        tooltip = "fixture tooltip",
        url = "https://hydra.nixos.org/jobset/nixos/unstable/evals",
        channel = "nixos-unstable",
        stale = false,
        observedAt = 1700000000,
    }
    decoded["stale"] = {
        state = "stale",
        stale = true,
        text = "73%",
        tooltip = "fixture tooltip",
        url = "https://hydra.nixos.org/jobset/nixos/unstable/evals",
        channel = "nixos-unstable",
        error = "fetch_failed",
        observedAt = 1700000000,
    }
    -- The helper's answers while another session holds the cache lock.
    decoded["busy_stale"] = {
        state = "stale",
        stale = true,
        text = "73%",
        tooltip = "fixture tooltip",
        url = "https://hydra.nixos.org/jobset/nixos/unstable/evals",
        channel = "nixos-unstable",
        error = "refresh_in_progress",
        observedAt = 1700000000,
    }
    -- The helper refusing a request for a reason of its own: not a busy lock.
    decoded["refused_error"] = {
        state = "error",
        text = "ERR",
        channel = "nixos-unstable",
        error = "unsupported_channel",
    }
    decoded["busy_error"] = {
        state = "error",
        text = "ERR",
        channel = "nixos-unstable",
        error = "refresh_in_progress",
    }
    local function lastInterval() return intervals[#intervals] end
    local function complete(index, stdout)
        launches[index].callback({
            exitCode = 0,
            stdout = stdout,
            stderr = "",
            timedOut = false,
        })
    end
"""


class ServiceClockTests(LuauHarness):
    """H-3: a backward wall-clock step must not suppress polls or Refresh."""

    def run_service(self, checks: str, *, monotonic: bool) -> None:
        prefix = (
            f"local HAS_MONOTONIC = {'true' if monotonic else 'false'}\n"
            + textwrap.dedent(SERVICE_HOST_PREFIX)
        )
        self.run_entry("service.luau", prefix, checks)

    def test_backward_wall_clock_step_with_monotonic_clock(self) -> None:
        self.run_service(
            r"""
            assert(#launches == 1, "service did not start its first fetch")
            complete(1, "running")
            assert(stateValues.hydra_status.state == "running")

            -- A clock correction moves wall time back one hour while 31
            -- seconds really pass: the scheduled poll must run.
            wallNow -= 3600
            monotonicNow += 31
            update()
            assert(#launches == 2, "scheduled poll was suppressed: " .. #launches)
            complete(2, "running")

            -- Control: the cooldown still applies to real elapsed time, even
            -- if the wall clock jumps forward.
            monotonicNow += 5
            wallNow += 7200
            update()
            onIpc("refresh")
            assert(#launches == 2, "cooldown ignored: " .. #launches)

            monotonicNow += 30
            wallNow -= 86400
            onIpc("refresh")
            assert(#launches == 3, "Refresh was suppressed: " .. #launches)
            assert(string.find(launches[3].command, "--force-refresh", 1, true))
            """,
            monotonic=True,
        )

    def test_backward_wall_clock_step_without_monotonic_clock(self) -> None:
        self.run_service(
            r"""
            assert(#launches == 1)
            complete(1, "running")

            -- Control: a forward step inside the cooldown is still throttled.
            wallNow += 5
            update()
            assert(#launches == 1, "cooldown ignored")

            wallNow -= 3600
            update()
            assert(#launches == 2, "scheduled poll was suppressed: " .. #launches)
            complete(2, "running")

            wallNow -= 60
            onIpc("refresh")
            assert(#launches == 3, "Refresh was suppressed: " .. #launches)
            """,
            monotonic=False,
        )


SERVICE_STANDIN = r'''
import subprocess, sys, time
# Stands in for Noctalia: runs the command the way runAsync does (/bin/sh -c)
# and then just stays alive until the test kills it.
subprocess.Popen(["/bin/sh", "-c", sys.argv[1]], stdout=subprocess.DEVNULL,
                 stderr=subprocess.DEVNULL)
time.sleep(120)
'''


def in_pid_namespace(*command: str) -> list[str]:
    """Run COMMAND as init of a private user and PID namespace.

    --kill-child ties the namespace to the unshare process: when that process
    dies, however it dies, the kernel kills the namespace's init and with it
    everything inside. Without it, killing unshare alone leaves the forked
    init (and whatever it started) running on its own.
    """
    return ["unshare", "-Urpf", "--kill-child", "--mount-proc", *command]


def pid_namespace_problem() -> str | None:
    """Why a private PID namespace cannot be made here, or None if it can."""
    if shutil.which("unshare") is None:
        return "the unshare command is not installed"
    probe = subprocess.run(
        in_pid_namespace("true"),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if probe.returncode == 0:
        return None
    detail = probe.stderr.strip() or f"exit status {probe.returncode}"
    return f"unprivileged user and PID namespaces are not available ({detail})"


def skip_without_pid_namespaces(test: unittest.TestCase) -> None:
    """Skip LOUDLY: a skipped test is a guard nobody is exercising.

    Such hosts (for example a CI runner whose AppArmor policy restricts
    unprivileged user namespaces) must still pass, so this skips rather than
    fails, but it says so on stderr, and as a GitHub Actions warning when run
    there, instead of leaving only an "s" in the progress line.
    """
    problem = pid_namespace_problem()
    if problem is None:
        return
    message = (
        f"{test.id()} SKIPPED, NOT EXERCISED: {problem}. "
        "The PID-reuse guard of the helper was not tested in this run."
    )
    print(f"\nWARNING: {message}", file=sys.stderr, flush=True)
    if os.environ.get("GITHUB_ACTIONS"):
        print(f"::warning title=Test skipped::{message}", flush=True)
    test.skipTest(message)


class ProductionShapeTests(LuauHarness):
    """The command service.luau really builds, run under a stand-in service."""

    def production_command(self) -> str:
        """Ask service.luau (on the mock host) for its first helper command."""
        prefix = textwrap.dedent(SERVICE_HOST_PREFIX).replace(
            '"/fixture/plugin"', json.dumps(str(PLUGIN))
        )
        prefix = "local HAS_MONOTONIC = true\n" + prefix
        output = self.run_entry(
            "service.luau",
            prefix,
            r"""
            assert(#launches == 1, "service did not start its first fetch")
            print("COMMAND:" .. launches[1].command)
            """,
        )
        lines = [line for line in output.splitlines() if line.startswith("COMMAND:")]
        self.assertEqual(len(lines), 1, output)
        return lines[0][len("COMMAND:"):]

    def stop_after_killing_the_service(self, *, reap: bool) -> None:
        command = self.production_command()
        self.assertIn("timeout -k 3s 55s bash", command)
        fixture = FixtureRun()
        service = None
        try:
            service = subprocess.Popen(
                ["python3", "-c", SERVICE_STANDIN, command],
                cwd=REPOSITORY,
                env=fixture.environment(HYDRA_FAKE_DELAY="3"),
                start_new_session=True,
            )
            deadline = time.monotonic() + 15
            while not fixture.requests() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(len(fixture.requests()), 1)
            service.kill()  # the stand-in's exact PID
            if reap:
                service.wait(timeout=5)
            else:
                # Not reaped: the killed service lingers as a zombie, still
                # present in /proc, until this test waits for it below.
                deadline = time.monotonic() + 5
                state = ""
                while state != "Z" and time.monotonic() < deadline:
                    state = Path(f"/proc/{service.pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
                    time.sleep(0.02)
                self.assertEqual(state, "Z", "the stand-in should be a zombie")
            # The request in flight may finish (3 s); nothing may follow it.
            left = wait_for_empty_session(service.pid, 9)
            self.assertEqual(left, [], "helper outlived its service")
            if not reap:
                self.assertTrue(
                    Path(f"/proc/{service.pid}").exists(), "the zombie was reaped early"
                )
            self.assertLessEqual(len(fixture.requests()), 2, fixture.requests())
            self.assertTrue(lock_is_free(fixture.lock_file))
            self.assertFalse(fixture.cache_file.exists())
        finally:
            if service is not None:
                kill_session(service.pid)
                service.wait(timeout=5)
            fixture.close()

    def test_helper_stops_when_the_service_exits(self) -> None:
        """service -> sh -> timeout -> helper: killing the service stops the helper.

        The helper's own parent is the GNU timeout wrapper, which outlives the
        service, so the helper has to watch the service itself.
        """
        self.stop_after_killing_the_service(reap=True)

    def test_helper_stops_when_the_service_is_a_zombie(self) -> None:
        """A dead service nobody has waited for yet still has a /proc entry."""
        self.stop_after_killing_the_service(reap=False)

    def test_helper_stops_when_the_service_pid_is_reused(self) -> None:
        """The watched PID now belongs to another process: not our service.

        Runs in a private PID namespace so the PID can be handed to a new
        process deterministically, without touching any real process.
        """
        skip_without_pid_namespaces(self)
        script = r"""
        sleep 100 & victim=$!
        "$1" --channel nixos-unstable --parent-pid "$victim" >/dev/null 2>"$2" &
        helper=$!
        for _ in $(seq 300); do
          [ -s "$HYDRA_FAKE_REQUEST_LOG" ] && break
          sleep 0.05
        done
        [ -s "$HYDRA_FAKE_REQUEST_LOG" ] || exit 90
        kill "$victim"
        wait "$victim" 2>/dev/null
        echo $((victim - 1)) >/proc/sys/kernel/ns_last_pid || exit 91
        sleep 100 & reused=$!
        [ "$reused" = "$victim" ] || exit 92
        # A live process now has the watched PID, with a later start time.
        wait "$helper"
        status=$?
        kill "$reused"
        exit "$status"
        """
        fixture = FixtureRun()
        errors = fixture.root / "helper.err"
        runner = None
        try:
            runner = subprocess.Popen(
                in_pid_namespace("sh", "-c", script, "sh", str(HELPER), str(errors)),
                cwd=REPOSITORY,
                env=fixture.environment(HYDRA_FAKE_DELAY="2"),
                start_new_session=True,
            )
            status = runner.wait(timeout=40)
            self.assertNotIn(status, (90, 91, 92), f"namespace setup failed ({status})")
            self.assertEqual(status, 1, errors.read_text())
            self.assertIn("parent process exited", errors.read_text())
            self.assertLessEqual(len(fixture.requests()), 2, fixture.requests())
            self.assertTrue(lock_is_free(fixture.lock_file))
        finally:
            if runner is not None:
                if runner.poll() is None:
                    # runner is the unshare process itself. --kill-child makes
                    # its death take the namespace's init, and so everything
                    # inside, with it.
                    runner.kill()
                    runner.wait(timeout=5)
            fixture.close()

    def test_killing_the_namespace_runner_takes_the_namespace_down(self) -> None:
        """The cleanup of the PID-reuse test leaves nothing running."""
        skip_without_pid_namespaces(self)
        runner = subprocess.Popen(
            in_pid_namespace("sh", "-c", "sleep 60 & wait"),
            start_new_session=True,
        )
        init = None
        try:
            children = Path(f"/proc/{runner.pid}/task/{runner.pid}/children")
            deadline = time.monotonic() + 10
            while init is None and time.monotonic() < deadline:
                found = children.read_text().split() if children.exists() else []
                init = int(found[0]) if found else None
                time.sleep(0.02)
            self.assertIsNotNone(init, "unshare did not start the namespace's init")
            runner.kill()  # our own Popen
            runner.wait(timeout=5)
            deadline = time.monotonic() + 5
            while Path(f"/proc/{init}").exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertFalse(
                Path(f"/proc/{init}").exists(), "the namespace's init outlived its runner"
            )
        finally:
            runner.kill()
            runner.wait(timeout=5)


def luau_literal(value: object) -> str:
    """Render decoded JSON as a Luau constructor, as noctalia.json.decode would."""
    if value is None:
        return "nil"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "{" + ", ".join(luau_literal(item) for item in value) + "}"
    if isinstance(value, dict):
        return "{" + ", ".join(
            f"[{json.dumps(key, ensure_ascii=False)}] = {luau_literal(item)}"
            for key, item in value.items()
        ) + "}"
    raise TypeError(value)


def translations() -> dict[str, str]:
    def walk(node: dict[str, object], prefix: str):
        for key, child in node.items():
            dotted = f"{prefix}.{key}" if prefix else key
            if isinstance(child, dict):
                yield from walk(child, dotted)
            else:
                yield dotted, str(child)

    english = json.loads((PLUGIN / "translations" / "en.json").read_text(encoding="utf-8"))
    return dict(walk(english, ""))


# Noctalia's tr: look the key up, substitute {name}; a missing key fails here.
TRANSLATING_HOST = r"""
    local TRANSLATIONS = __TRANSLATIONS__
    noctalia.tr = function(key, arguments)
        local template = TRANSLATIONS[key]
        assert(template ~= nil, "missing translation " .. tostring(key))
        return (string.gsub(template, "{([%w_]+)}", function(name)
            local value = if arguments ~= nil then arguments[name] else nil
            if value == nil then
                return "{" .. name .. "}"
            end
            return tostring(value)
        end))
    end
    decoded["payload"] = __PAYLOAD__
"""


class ServiceHarness(LuauHarness):
    """service.luau on the mock host, with the host's checks appended."""

    def run_service(self, checks: str, *, monotonic: bool) -> None:
        prefix = (
            f"local HAS_MONOTONIC = {'true' if monotonic else 'false'}\n"
            + textwrap.dedent(SERVICE_HOST_PREFIX)
        )
        self.run_entry("service.luau", prefix, checks)


class ServiceBackoffTests(ServiceHarness):
    """After consecutive failed polls the automatic poll interval doubles."""

    def test_failures_double_the_interval_up_to_an_hour_and_success_resets(self) -> None:
        self.run_service(
            r"""
            local MINUTE = 60000
            assert(lastInterval() == 60 * MINUTE, "start at the configured interval")
            complete(1, "running")
            config.refresh_interval_minutes = 1
            onConfigChanged()
            assert(lastInterval() == MINUTE)
            complete(2, "running")
            assert(lastInterval() == MINUTE, "a success keeps the configured interval")

            -- Failures of every kind: exit code, timeout, bad JSON, a helper
            -- that answers with its stale cache or with an error of its own,
            -- and output the host cut short. (A command that never started
            -- has its own test.)
            local function failWith(kind)
                monotonicNow += 60
                update()
                local index = #launches
                local callback = launches[index].callback
                if kind == "exit" then
                    callback({ exitCode = 22, stdout = "", stderr = "boom", timedOut = false })
                elseif kind == "timeout" then
                    callback({ exitCode = 124, stdout = "", stderr = "", timedOut = true })
                elseif kind == "json" then
                    callback({ exitCode = 0, stdout = "not json", stderr = "", timedOut = false })
                elseif kind == "stale" then
                    complete(index, "stale")
                elseif kind == "error" then
                    complete(index, "refused_error")
                elseif kind == "truncated" then
                    callback({ exitCode = 0, stdout = "running", stderr = "", timedOut = false, stdoutTruncated = true })
                elseif kind == "stderr truncated" then
                    callback({ exitCode = 0, stdout = "running", stderr = "x", timedOut = false, stderrTruncated = true })
                end
            end
            local expected = { 2, 4, 8, 16, 32, 60, 60 }
            local kinds = { "exit", "timeout", "json", "stale", "error", "truncated", "stderr truncated" }
            for i, minutes in ipairs(expected) do
                failWith(kinds[i])
                assert(
                    lastInterval() == minutes * MINUTE,
                    "failure " .. i .. " (" .. kinds[i] .. "): " .. tostring(lastInterval())
                )
            end

            -- A success returns to the configured interval at once.
            monotonicNow += 3600
            update()
            complete(#launches, "running")
            assert(lastInterval() == MINUTE, "success did not reset: " .. tostring(lastInterval()))
            """,
            monotonic=True,
        )

    def test_backoff_is_never_shorter_than_the_configured_interval(self) -> None:
        self.run_service(
            r"""
            local MINUTE = 60000
            for _, minutes in ipairs({ 30, 60, 90, 1440 }) do
                config.refresh_interval_minutes = minutes
                complete(#launches, "running")
                onConfigChanged()
                for _ = 1, 4 do
                    launches[#launches].callback({ exitCode = 22, stdout = "", stderr = "x", timedOut = false })
                    monotonicNow += 60
                    update()
                end
                -- Doubling stops at an hour, or at the configured interval if
                -- that is already longer.
                local want = math.max(minutes, 60)
                assert(
                    lastInterval() == want * MINUTE,
                    minutes .. " minutes became " .. tostring(lastInterval())
                )
            end
            """,
            monotonic=True,
        )

    def test_manual_refresh_works_immediately_and_settings_changes_reset(self) -> None:
        self.run_service(
            r"""
            local MINUTE = 60000
            complete(1, "running")
            config.refresh_interval_minutes = 1
            onConfigChanged()
            complete(2, "running")
            for _ = 1, 3 do
                monotonicNow += 60
                update()
                launches[#launches].callback({ exitCode = 22, stdout = "", stderr = "x", timedOut = false })
            end
            assert(lastInterval() == 8 * MINUTE)

            -- Refresh is not delayed by the backoff, only by the 30 s cooldown.
            local before = #launches
            monotonicNow += 31
            onIpc("refresh")
            assert(#launches == before + 1, "Refresh was held back by the backoff")
            assert(string.find(launches[#launches].command, "--force-refresh", 1, true))
            -- Only automatic polls count: its failure changes nothing.
            launches[#launches].callback({ exitCode = 22, stdout = "", stderr = "x", timedOut = false })
            assert(lastInterval() == 8 * MINUTE, "a failed Refresh counted: " .. tostring(lastInterval()))

            -- Nor does any other forced poll: the IPC force-refresh ...
            monotonicNow += 31
            onIpc("force-refresh")
            launches[#launches].callback({ exitCode = 124, stdout = "", stderr = "", timedOut = true })
            assert(lastInterval() == 8 * MINUTE, "a failed force-refresh counted")

            -- ... and every automatic failure still does.
            monotonicNow += 60
            update()
            launches[#launches].callback({ exitCode = 22, stdout = "", stderr = "x", timedOut = false })
            assert(lastInterval() == 16 * MINUTE)

            -- Changing a setting starts over. The count is still 16 minutes'
            -- worth here: no success has come in between to reset it.
            monotonicNow += 31
            onConfigChanged()
            assert(lastInterval() == MINUTE, "settings change kept the backoff")
            """,
            monotonic=True,
        )

    def test_a_settings_change_returns_a_backed_off_poll_to_the_interval(self) -> None:
        """With no success in between, so only the settings change can reset it."""
        self.run_service(
            r"""
            local MINUTE = 60000
            for _, minutes in ipairs({ 1, 30 }) do
                config.refresh_interval_minutes = minutes
                onConfigChanged()
                -- Let the polls the change started finish (a success each).
                while inFlight do
                    complete(#launches, "running")
                end
                for _ = 1, 3 do
                    monotonicNow += 60
                    update()
                    launches[#launches].callback({ exitCode = 22, stdout = "", stderr = "x", timedOut = false })
                end
                local backedOff = math.min(minutes * 8, 60)
                assert(
                    lastInterval() == backedOff * MINUTE,
                    minutes .. " minutes backed off to " .. tostring(lastInterval())
                )
                onConfigChanged()
                assert(
                    lastInterval() == minutes * MINUTE,
                    minutes .. " minutes kept the backoff after a settings change: "
                        .. tostring(lastInterval())
                )
            end
            """,
            monotonic=True,
        )

    def test_a_successful_refresh_resets_the_backoff(self) -> None:
        self.run_service(
            r"""
            local MINUTE = 60000
            complete(1, "running")
            config.refresh_interval_minutes = 1
            onConfigChanged()
            complete(2, "running")
            for _ = 1, 3 do
                monotonicNow += 60
                update()
                launches[#launches].callback({ exitCode = 22, stdout = "", stderr = "x", timedOut = false })
            end
            assert(lastInterval() == 8 * MINUTE)
            monotonicNow += 31
            onIpc("refresh")
            complete(#launches, "running")
            assert(lastInterval() == MINUTE, "a successful Refresh did not reset: " .. tostring(lastInterval()))
            """,
            monotonic=True,
        )

    def test_a_busy_cache_lock_is_neither_a_failure_nor_a_success(self) -> None:
        self.run_service(
            r"""
            local MINUTE = 60000
            complete(1, "running")
            config.refresh_interval_minutes = 1
            onConfigChanged()
            complete(2, "running")
            for _ = 1, 2 do
                monotonicNow += 60
                update()
                launches[#launches].callback({ exitCode = 22, stdout = "", stderr = "x", timedOut = false })
            end
            assert(lastInterval() == 4 * MINUTE)
            local sent = #intervals

            -- Another session is fetching: warm cache (stale) and cold (error).
            for _, answer in ipairs({ "busy_stale", "busy_error", "busy_stale" }) do
                monotonicNow += 60
                update()
                complete(#launches, answer)
            end
            assert(lastInterval() == 4 * MINUTE, "busy answer changed the wait: " .. tostring(lastInterval()))
            assert(#intervals == sent, "busy answer re-armed the timer")

            -- It counts for nothing the other way either: no reset.
            monotonicNow += 60
            update()
            launches[#launches].callback({ exitCode = 22, stdout = "", stderr = "x", timedOut = false })
            assert(lastInterval() == 8 * MINUTE)

            -- A real stale answer (Hydra unreachable) still counts.
            monotonicNow += 60
            update()
            complete(#launches, "stale")
            assert(lastInterval() == 16 * MINUTE)
            """,
            monotonic=True,
        )

    def test_a_fresh_cached_answer_under_a_busy_lock_is_a_success(self) -> None:
        """The helper serves a cache under a minute old as an ordinary result."""
        self.run_service(
            r"""
            local MINUTE = 60000
            complete(1, "running")
            config.refresh_interval_minutes = 1
            onConfigChanged()
            complete(2, "running")
            for _ = 1, 2 do
                monotonicNow += 60
                update()
                launches[#launches].callback({ exitCode = 22, stdout = "", stderr = "x", timedOut = false })
            end
            assert(lastInterval() == 4 * MINUTE)
            -- The answer for a busy lock with a fresh cache is not marked
            -- refresh_in_progress (see the helper test): it is a success.
            monotonicNow += 60
            update()
            complete(#launches, "running")
            assert(lastInterval() == MINUTE, "a fresh cached answer did not reset: " .. tostring(lastInterval()))
            """,
            monotonic=True,
        )

    def test_a_command_that_never_started_counts_as_a_failure(self) -> None:
        self.run_service(
            r"""
            local MINUTE = 60000
            complete(1, "running")
            config.refresh_interval_minutes = 1
            onConfigChanged()
            complete(2, "running")
            runAsyncResult = false
            local before = #launches
            monotonicNow += 60
            update()
            assert(#launches == before + 1, "automatic poll was not attempted")
            assert(lastInterval() == 2 * MINUTE, "refused start did not count: " .. tostring(lastInterval()))
            -- It is not stuck "in flight": the next poll tries again.
            monotonicNow += 120
            update()
            assert(#launches == before + 2, "a refused start left the service in flight")
            assert(lastInterval() == 4 * MINUTE)
            -- A forced poll refused to start does not count.
            monotonicNow += 31
            onIpc("refresh")
            assert(#launches == before + 3)
            assert(lastInterval() == 4 * MINUTE)
            """,
            monotonic=True,
        )


class ServiceQueueTests(ServiceHarness):
    """A Refresh that arrives while a poll runs waits for it; it is not dropped."""

    FAIL = 'callback({ exitCode = 22, stdout = "", stderr = "x", timedOut = false })'

    def test_refresh_during_a_poll_runs_once_when_it_ends(self) -> None:
        self.run_service(
            r"""
            -- The startup poll is still running when Refresh is pressed, 31 s
            -- in (a click inside the first 30 s is refused by the cooldown).
            assert(#launches == 1 and inFlight)
            monotonicNow += 31
            onIpc("refresh")
            assert(#launches == 1, "a second poll started while one was running")
            complete(1, "running")
            assert(#launches == 2, "the Refresh was dropped")
            assert(string.find(launches[2].command, "--force-refresh", 1, true), "it must bypass the TTLs")
            complete(2, "running")
            assert(#launches == 2, "one Refresh ran twice")

            -- The click cooldown still holds for clicks after the queued poll.
            onIpc("refresh")
            assert(#launches == 2, "the cooldown no longer holds")

            -- During a scheduled poll, a burst of Refresh and force-refresh
            -- events (duplicate placements) is one more poll, not one each.
            monotonicNow += 60
            update()
            assert(#launches == 3 and not string.find(launches[3].command, "--force-refresh", 1, true))
            monotonicNow += 31
            onIpc("refresh")
            onIpc("refresh")
            onIpc("force-refresh")
            onIpc("refresh")
            assert(#launches == 3)
            complete(3, "running")
            assert(#launches == 4, "the burst was dropped or doubled")
            assert(string.find(launches[4].command, "--force-refresh", 1, true))
            complete(4, "running")
            assert(#launches == 4)
            """,
            monotonic=True,
        )

    def test_a_refresh_after_a_channel_change_is_not_satisfied_by_the_old_forced_poll(self) -> None:
        """A forced poll for the old channel can't stand in for a Refresh of the new one."""
        self.run_service(
            r"""
            complete(1, "running")
            monotonicNow += 31
            onIpc("refresh")                      -- A: a forced poll of the old channel
            assert(#launches == 2 and activeForceNetwork)
            assert(string.find(launches[2].command, "'nixos-unstable'", 1, true))

            config.channel_preset = "nixpkgs-unstable"
            onConfigChanged()
            monotonicNow += 31                    -- A is still running, past the cooldown
            onIpc("refresh")                      -- B: Refresh the new channel
            assert(#launches == 2, "B's poll overlapped A's")

            complete(2, "running")
            assert(#launches == 3, "the poll for the new settings did not start")
            assert(string.find(launches[3].command, "'nixpkgs-unstable'", 1, true))
            assert(
                string.find(launches[3].command, "--force-refresh", 1, true),
                "B's Refresh was absorbed by A's forced poll of the old channel"
            )
            complete(3, "running")
            assert(#launches == 3, "one queued Refresh ran twice")

            -- Control: with the settings unchanged, the running forced poll
            -- does satisfy another Refresh.
            monotonicNow += 31
            onIpc("refresh")
            assert(#launches == 4 and activeForceNetwork)
            monotonicNow += 31
            onIpc("refresh")
            complete(4, "running")
            assert(#launches == 4, "a same-settings Refresh ran again")
            """,
            monotonic=True,
        )

    def test_a_refresh_inside_the_click_cooldown_is_not_queued(self) -> None:
        """The cooldown runs from the start of the running poll, queued or not."""
        self.run_service(
            r"""
            complete(1, "running")
            monotonicNow += 60
            update()                              -- a scheduled poll starts at t
            assert(#launches == 2)
            monotonicNow += 1
            onIpc("refresh")                      -- 1 s in: refused, as when idle
            complete(2, "running")
            assert(#launches == 2, "a click inside the cooldown ran a forced poll")

            -- force-refresh bypasses the cooldown, as it does when idle.
            monotonicNow += 60
            update()
            monotonicNow += 1
            onIpc("force-refresh")
            complete(3, "running")
            assert(#launches == 4 and string.find(launches[4].command, "--force-refresh", 1, true))
            complete(4, "running")

            -- 31 s into a running poll the cooldown is over: queued.
            monotonicNow += 60
            update()
            monotonicNow += 31
            onIpc("refresh")
            complete(5, "running")
            assert(#launches == 6, "a click after the cooldown was dropped")
            """,
            monotonic=True,
        )

    def test_refresh_during_a_refresh_is_satisfied_by_it(self) -> None:
        self.run_service(
            r"""
            complete(1, "running")
            monotonicNow += 31
            onIpc("refresh")
            assert(#launches == 2 and activeForceNetwork)
            onIpc("refresh")
            onIpc("force-refresh")
            complete(2, "running")
            assert(#launches == 2, "a Refresh that the running Refresh already covers ran again")
            """,
            monotonic=True,
        )

    def test_a_waiting_refresh_survives_a_settings_change_mid_poll(self) -> None:
        self.run_service(
            r"""
            complete(1, "running")
            monotonicNow += 60
            update()
            assert(#launches == 2)
            monotonicNow += 31
            onIpc("refresh")
            config.close_threshold = 80
            onConfigChanged()
            complete(2, "running")
            assert(#launches == 3, "the poll was not repeated")
            assert(string.find(launches[3].command, "--force-refresh", 1, true), "the Refresh was lost")
            assert(string.find(launches[3].command, "80", 1, true), "the new settings were not used")
            """,
            monotonic=True,
        )

    def test_a_failed_queued_refresh_does_not_count_toward_the_backoff(self) -> None:
        self.run_service(
            rf"""
            complete(1, "running")
            config.refresh_interval_minutes = 1
            onConfigChanged()
            complete(2, "running")
            monotonicNow += 60
            update()
            monotonicNow += 31
            onIpc("refresh")
            local sent = #intervals
            launches[3].{self.FAIL}   -- the scheduled poll: counts
            assert(lastInterval() == 2 * 60000)
            assert(#launches == 4)
            sent = #intervals
            launches[4].{self.FAIL}   -- the queued Refresh: does not
            assert(#intervals == sent, "a failed queued poll counted")
            assert(lastInterval() == 2 * 60000)
            """,
            monotonic=True,
        )


class ServiceDependencyTests(ServiceHarness):
    """The mock host's commandExists always says yes; here it does not."""

    def test_commands_the_plugin_does_not_declare_are_not_required(self) -> None:
        self.run_service(
            r"""
            complete(1, "running")
            -- A system without tr (or with no browser opener) still polls.
            noctalia.commandExists = function(command)
                return command ~= "tr" and command ~= "xdg-open"
            end
            monotonicNow += 60
            update()
            assert(#launches == 2, "a missing undeclared command stopped the poll")
            """,
            monotonic=True,
        )

    def test_a_missing_declared_command_is_reported_and_is_not_a_failed_poll(self) -> None:
        self.run_service(
            r"""
            local MINUTE = 60000
            complete(1, "running")
            config.refresh_interval_minutes = 1
            onConfigChanged()
            complete(2, "running")
            local sent = #intervals
            noctalia.commandExists = function(command) return command ~= "curl" end
            monotonicNow += 60
            update()
            assert(#launches == 2, "a poll started without curl")
            local status = stateValues["hydra_status"]
            -- With a last good result on hand the error shows as a stale one.
            assert(status.state == "stale" or status.state == "error", tostring(status.state))
            assert(
                string.find(tostring(status.error), "widget.missing_dependency", 1, true),
                "the missing command was not reported: " .. tostring(status.error)
            )
            assert(#intervals == sent, "a missing command counted toward the backoff")
            """,
            monotonic=True,
        )


class ServiceBackoffCountingTests(ServiceHarness):
    """Which polls count: only the ones the host's timer starts (update())."""

    FAIL = ServiceQueueTests.FAIL

    def test_the_startup_poll_never_counts(self) -> None:
        self.run_service(
            rf"""
            local sent = #intervals
            assert(#launches == 1)
            launches[1].{self.FAIL}
            assert(#intervals == sent, "a failed startup poll counted")
            -- The first failed timer poll is the first to count.
            monotonicNow += 60
            update()
            launches[2].{self.FAIL}
            assert(#intervals == sent + 1, "a failed timer poll did not count")
            """,
            monotonic=True,
        )

    def test_the_poll_a_settings_change_starts_never_counts(self) -> None:
        self.run_service(
            rf"""
            complete(1, "running")
            config.refresh_interval_minutes = 1
            onConfigChanged()
            assert(#launches == 2)
            local sent = #intervals
            launches[2].{self.FAIL}
            assert(#intervals == sent, "a failed settings-change poll counted")
            assert(lastInterval() == 60000)

            -- Nor does the re-run of a poll a settings change interrupted.
            monotonicNow += 60
            update()
            onConfigChanged()
            sent = #intervals
            launches[3].{self.FAIL}
            assert(#launches == 4, "the interrupted poll was not re-run")
            assert(#intervals == sent)
            launches[4].{self.FAIL}
            assert(#intervals == sent, "a failed re-run counted")
            """,
            monotonic=True,
        )


class ServiceTranslationTests(LuauHarness):
    """HUE-1: the service turns helper facts and keys into translated text."""

    def render(
        self, payload: dict[str, object], catalog: dict[str, str] | None = None
    ) -> dict[str, str]:
        prefix = (
            "local HAS_MONOTONIC = true\n"
            + textwrap.dedent(SERVICE_HOST_PREFIX)
            + textwrap.dedent(TRANSLATING_HOST)
            .replace("__TRANSLATIONS__", luau_literal(catalog or translations()))
            .replace("__PAYLOAD__", luau_literal(payload))
        )
        output = self.run_entry(
            "service.luau",
            prefix,
            r"""
            complete(1, "payload")
            local status = stateValues.hydra_status
            for _, field in ipairs({ "state", "text", "tooltip", "error" }) do
                print("<<" .. field .. ">>" .. tostring(status[field]) .. "<<end>>")
            end
            """,
        )
        return dict(re.findall(r"<<(\w+)>>(.*?)<<end>>", output, re.DOTALL))

    @staticmethod
    def baseline_tooltip(payload: dict[str, object]) -> str:
        lines = str(payload["tooltip"]).splitlines()
        lines = [line for line in lines if line != "Left click refreshes. Right click opens Hydra."]
        return "\n".join(lines).rstrip("\n")

    def test_translated_tooltip_matches_the_baseline_wording(self) -> None:
        scenarios = {
            "running": {},
            "close": {"args": ("--close-threshold", "50")},
            "failed gate": {"gate": 1},
            "canceled gate": {"gate": 4},
            "published": {"gate": 0, "published": True},
        }
        for label, scenario in scenarios.items():
            with self.subTest(scenario=label):
                fixture = FixtureRun()
                try:
                    args = tuple(scenario.get("args", ()))
                    if "gate" in scenario:
                        fixture.set_gate(finished=True, buildstatus=scenario["gate"])
                    new, _ = fixture.run(extra_args=args)
                    if scenario.get("published"):
                        # Publish after the gate was cached, as in production.
                        fixture.set_published(True)
                        fixture.set_now(START_TIME + 61)
                        new, _ = fixture.run(extra_args=args)
                    old, _ = fixture.run(fixture.baseline, extra_args=args)
                finally:
                    fixture.close()
                expected = self.baseline_tooltip(old).replace("Cancelled", "Canceled")
                rendered = self.render(new)
                self.assertEqual(rendered["tooltip"], expected)
                self.assertEqual(rendered["text"], old["text"])
                self.assertEqual(rendered["state"], old["state"])

    def test_every_displayed_line_comes_from_translations(self) -> None:
        pseudo = {key: f"«{value}»" for key, value in translations().items()}
        fixture = FixtureRun()
        try:
            fixture.set_published(True)
            launched, _ = fixture.run()
            fixture.set_published(False)
            fixture.set_now(START_TIME + 3601)
            stale, _ = fixture.run(
                env=fixture.environment(HYDRA_FAKE_FAIL_PATTERN=f"/eval/{EVAL_ID}")
            )
            fixture.cache_file.unlink()
            error, _ = fixture.run(env=fixture.environment(HYDRA_FAKE_FAIL_PATTERN="/evals"))
        finally:
            fixture.close()
        self.assertEqual(self.render(launched, pseudo)["text"], "«Launched»")
        for payload in (launched, stale, error):
            with self.subTest(state=payload["state"]):
                rendered = self.render(payload, pseudo)
                for line in rendered["tooltip"].splitlines():
                    if line:
                        self.assertRegex(line, r"^«.*»$")

    def test_stale_and_error_wording(self) -> None:
        fixture = FixtureRun()
        try:
            good, _ = fixture.run()
            fixture.set_now(START_TIME + 61)
            stale, _ = fixture.run(
                env=fixture.environment(HYDRA_FAKE_FAIL_PATTERN=f"/eval/{EVAL_ID}")
            )
            fixture.cache_file.unlink()
            error, _ = fixture.run(env=fixture.environment(HYDRA_FAKE_FAIL_PATTERN="/evals"))
        finally:
            fixture.close()
        summary = self.render(good)["tooltip"]
        rendered = self.render(stale)
        self.assertEqual(rendered["state"], "stale")
        self.assertEqual(
            rendered["tooltip"],
            summary
            + "\n\nLast known status: 1 minute(s) old."
            + "\nRefresh failed; showing the last successful result."
            + f"\nCould not refresh Hydra evaluation #{EVAL_ID} progress.",
        )
        rendered = self.render(error)
        self.assertEqual((rendered["state"], rendered["text"]), ("error", "ERR"))
        self.assertEqual(
            rendered["tooltip"],
            "Hydra status unavailable.\nCould not find the latest nixos:unstable evaluation.",
        )

    def test_every_key_the_helper_emits_has_a_translation(self) -> None:
        source = HELPER.read_text(encoding="utf-8")
        catalog = translations()
        errors = set(re.findall(r"\b(?:fail_json|set_refresh_error) ([a-z_]+)", source))
        errors.update(re.findall(r'"error":"([a-z_]+)"', source))
        details = set(re.findall(r'\bdetail="([a-z_]+)"', source))
        mapping = source[source.index("gate_status_key() {"):source.index("status_is_blocked() {")]
        statuses = set(re.findall(r"\) key=([a-z_]+) ;;", mapping))
        self.assertGreaterEqual(len(errors), 14)
        self.assertEqual(len(details), 9)
        self.assertEqual(len(statuses), 13)
        expected = (
            [f"errors.{key}" for key in errors]
            + [f"detail.{key}" for key in details]
            + [f"gate_status.{key}" for key in statuses]
        )
        self.assertEqual(sorted(key for key in expected if key not in catalog), [])

    def test_user_visible_text_uses_us_spelling(self) -> None:
        for path in ("translations/en.json", "service.luau", "widget.luau", "panel.luau"):
            self.assertNotIn("Cancelled", (PLUGIN / path).read_text(encoding="utf-8"), path)
        self.assertEqual(translations()["gate_status.canceled"], "Canceled")
        fixture = FixtureRun()
        try:
            fixture.set_gate(finished=True, buildstatus=4)
            payload, _ = fixture.run()
        finally:
            fixture.close()
        self.assertEqual(payload["facts"]["gateStatus"], "canceled")
        self.assertIn("Canceled", self.render(payload)["tooltip"])


class LuauPresentationTests(LuauHarness):
    """Exercise the production widget and panel render paths in a mock host."""

    def test_widget_render_keeps_text_and_error_chrome_consistent(self) -> None:
        prefix = r"""
            local stateValues = { hydra_service_ready = true }
            local stateWatchers = {}
            local rendered = {}
            local config = {
                display_mode = "always",
                launched_glyph = "rocket",
                launched_color = "primary",
                close_glyph = "server-spark",
                close_color = "tertiary",
                stalled_glyph = "server-off",
                stalled_color = "error",
                running_glyph = "server-bolt",
                running_color = "secondary",
            }
            local noctalia = {
                getConfig = function(key) return config[key] end,
                tr = function(key, _arguments) return key end,
                log = function(_message) end,
                setUpdateInterval = function(_interval) end,
                state = {
                    get = function(key) return stateValues[key] end,
                    set = function(key, value)
                        stateValues[key] = value
                        if stateWatchers[key] ~= nil then stateWatchers[key](value) end
                    end,
                    watch = function(key, callback) stateWatchers[key] = callback end,
                },
            }
            local barWidget = {
                setGlyph = function(value) rendered.glyph = value end,
                setText = function(value) rendered.text = value end,
                setTooltip = function(value) rendered.tooltip = value end,
                setGlyphColor = function(value) rendered.glyphColor = value end,
                setColor = function(value) rendered.textColor = value end,
            }
        """
        checks = r"""
            local sequence = 0
            local function assertWidget(state, text, expectedText, expectedGlyph, expectedColor)
                sequence += 1
                rendered = {}
                local tooltip = state .. " tooltip"
                noctalia.state.set(STATUS_KEY, {
                    state = state,
                    text = text,
                    tooltip = tooltip,
                    loading = false,
                    config_key = "fixture",
                    protocol = 1,
                    sequence = sequence,
                })
                assert(rendered.text == expectedText, state .. " text: " .. tostring(rendered.text))
                assert(rendered.glyph == expectedGlyph, state .. " glyph: " .. tostring(rendered.glyph))
                assert(rendered.glyphColor == expectedColor, state .. " glyph color")
                assert(rendered.textColor == expectedColor, state .. " text color")
                assert(rendered.tooltip == tooltip, state .. " tooltip was not retained")
            end

            assertWidget("stale", "Launched", "ERR", "server-off", "error")
            assertWidget("error", "Launched", "ERR", "server-off", "error")
            assertWidget("launched", "Launched", "Launched", "rocket", "primary")
            assertWidget("stalled", "73%", "73%", "server-off", "error")
        """
        self.run_entry("widget.luau", prefix, checks)

    def test_panel_render_keeps_text_and_error_chrome_consistent(self) -> None:
        prefix = r"""
            local stateValues = {}
            local stateWatchers = {}
            local labels = {}
            local glyphs = {}
            local renderedTree = nil

            local function node(kind, properties, children)
                return { kind = kind, properties = properties or {}, children = children or {} }
            end
            local ui = {
                column = function(properties, children) return node("column", properties, children) end,
                row = function(properties, children) return node("row", properties, children) end,
                label = function(properties)
                    table.insert(labels, properties)
                    return node("label", properties)
                end,
                glyph = function(properties)
                    table.insert(glyphs, properties)
                    return node("glyph", properties)
                end,
                button = function(properties) return node("button", properties) end,
                separator = function() return node("separator") end,
            }
            local panel = {
                render = function(tree) renderedTree = tree end,
                close = function() end,
            }
            local noctalia = {
                tr = function(key, _arguments) return key end,
                log = function(_message) end,
                openSettings = function() end,
                commandExists = function(_command) return true end,
                runAsync = function(_command, _callback, _timeout) return true end,
                notifyError = function(_title, _message) end,
                state = {
                    get = function(key) return stateValues[key] end,
                    set = function(key, value)
                        stateValues[key] = value
                        if stateWatchers[key] ~= nil then stateWatchers[key](value) end
                    end,
                    watch = function(key, callback) stateWatchers[key] = callback end,
                },
            }
        """
        checks = r"""
            local function assertPanel(state, text, expectedText, expectedGlyph, expectedColor)
                labels = {}
                glyphs = {}
                renderedTree = nil
                noctalia.state.set(STATUS_KEY, {
                    state = state,
                    text = text,
                    loading = false,
                })
                assert(renderedTree ~= nil, state .. " panel did not render")
                assert(#labels == 2, state .. " unexpected label count: " .. tostring(#labels))
                assert(#glyphs == 1, state .. " unexpected glyph count: " .. tostring(#glyphs))
                local statusLabel = labels[2]
                local statusGlyph = glyphs[1]
                assert(statusLabel.text == expectedText, state .. " text: " .. tostring(statusLabel.text))
                assert(statusGlyph.name == expectedGlyph, state .. " glyph: " .. tostring(statusGlyph.name))
                assert(statusLabel.color == expectedColor, state .. " label color")
                assert(statusGlyph.color == expectedColor, state .. " glyph color")
            end

            assertPanel("stale", "Launched", "ERR", "server-off", "error")
            assertPanel("error", "Launched", "ERR", "server-off", "error")
            assertPanel("launched", "Launched", "Launched", "rocket", "primary")
            assertPanel("stalled", "73%", "73%", "server-off", "error")
        """
        self.run_entry("panel.luau", prefix, checks)


if __name__ == "__main__":
    unittest.main(verbosity=2)
