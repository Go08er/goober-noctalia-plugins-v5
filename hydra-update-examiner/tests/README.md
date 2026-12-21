# Hydra Update Examiner tests

Run the deterministic request-budget, compatibility, and Luau presentation
suite with:

```bash
python3 hydra-update-examiner/tests/test_request_budget.py
```

It runs the helper against a fake `curl` and fixture files and never contacts
Hydra. The comparison baseline is the helper that preceded the cache refactor,
vendored as `fixtures/hydra-channel-progress.baseline` (Git blob `6c6b255` from
commit `9be750a`; see `fixtures/README.md`). The suite needs no Git history and
runs from a shallow clone or a `git archive` export.

The helper reports facts and stable keys, not wording. Parity tests compare
readiness, detail, gate, blocker, progress and revision facts
(`presentation_facts.py`); the baseline's English tooltip is parsed into the
same facts, and its obsolete click-hint footer is ignored. A mock host also
renders the current facts through `service.luau` with `translations/en.json`
and must reproduce the baseline's tooltip wording, except for the US spelling
"Canceled". A pseudo-locale check requires every displayed line to come from a
translation, and every key the helper can report must exist in `en.json`.

The suite asserts the request budget per scenario, that two concurrent cold
callers share one fetch rather than duplicating it, and that the presentation
projection is unchanged for a fresh active evaluation. When the standalone
Luau runtime is available, mock Noctalia hosts also execute the production
widget and panel render paths and require stale/error text to agree with their
error chrome while live stalled percentages remain visible. A cold published
short-circuit cannot show fresh gate figures without making the requests it is
required to skip, so that scenario compares state rather than gate detail.
CI installs the checksum-pinned Luau 0.751 runtime and requires these checks;
local runs skip the Luau mock-host cases when Luau is unavailable.

Cache regressions reject malformed constituent arrays, preserve coherent stale
snapshots, and cover final-gate retries, manual repair, and schema-2 invalidation
while offline. An immediate warm-cache poll must use no HTTP requests and at
most ten jq processes; elapsed time is not a pass/fail threshold. The fake curl
also checks HTTPS restrictions and oversized-response handling.

Process-lifetime and request-identity tests cover the helper's stop conditions
and its requests. A production-shape test runs the exact command `service.luau`
builds under a stand-in service and requires the helper to stop when that
service is killed (reaped or left as a zombie), and a PID-reuse test, run in a
private PID namespace that dies with its runner, requires it to stop when the
watched PID is taken by another process. That test is skipped, with a warning on
stderr, where unprivileged PID namespaces are unavailable (a restrictive CI
runner, for example), and the guard is then not exercised. Mock-host tests cover
the failure backoff: only polls the host's timer starts count (not the startup,
settings-change, queued or Refresh polls), a busy cache lock is neutral when the
helper answers "refresh in progress" but a success when it serves a cache under
a minute old (a helper test pins both answers), a command that never started
counts, and a successful Refresh resets. They also cover a Refresh that arrives
while a poll runs: it waits for it, unless it falls inside the 30-second click
cooldown. A User-Agent test requires every request to carry
`hydra-update-examiner/<version>` and the repository URL.

An opt-in live comparison is available when network access is appropriate:

```bash
python3 hydra-update-examiner/tests/compare_live.py --channel nixos-unstable
```

The live tool runs each implementation once, delays every curl invocation by
three seconds, counts both curl invocations and wire-level HTTP requests, and
prints the presentation diff as JSON. It compares the same facts as the offline
parity tests (`presentation_facts.py`), so the removed click hint is not
reported as a difference; an offline test checks that projection. Exit status `2` means the candidate eval
changed between runs or a live eval identity was unavailable, so the parity
result is inconclusive rather than failed.

Endpoint behavior that constrains the implementation — why the compact HTML
eval list is used instead of `latest-eval` or the JSON list, and why no
conditional-request validators are sent — is documented in comments at the
relevant points in `../scripts/hydra-channel-progress`.
