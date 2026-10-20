# Wall-in-One companion tests

Run `python3 wall-in-one/tests/test_thin_client.py` from the repository root.
The behaviour tests need the standalone `luau` (and `luau-compile`) on `PATH`,
or named by `LUAU=/path/to/luau` and `LUAU_COMPILE=/path/to/luau-compile`; a
run that cannot find them fails, so it never passes without testing anything.
Set `WALL_IN_ONE_ALLOW_NO_LUAU=1` to skip those tests on purpose.
With Luau installed, the tests execute production entries in a mock Noctalia
host. No installed wallpaper app, live sockets, or desktop services are used.

Coverage includes direct migration/validation preflight, loaded/masked/absent
user-unit handling, fatal and slow startup failures, and opening configuration
while startup is pending. Install-kind tests cover Nix only, system only,
several Nix links (one kind), `/usr/local/bin` (not a system package), both
kinds (conflict: nothing started, only status sent, also when found mid-start
or when the service reports a kind), the executable override (no check, direct
start), a Refresh recheck, `LOGNAME` for an unset `USER`, and a direct start
pinned to the install found. A reported `install_kind` is covered for
display, a 0.3 reply without it, an unknown value, `source`, and the mismatch
notice with its restart advice. A missing user unit starts the service
directly (no unit, or no user manager seen twice); a temporary `systemctl`
failure starts nothing; masked and bad units stay off. The keep-alive tests cover:
- the 5/15/60/300-second backoff and its reset;
- at most three starts in any minute;
- deferring to systemd's own restarts;
- start-limit-hit and exit 78 on the slow cadence;
- no start while the app's upgrade locks are held, or when the lock probe
  cannot tell;
- the raise-or-launch app opener. The service tests also cover the published display
mode, colors display and skipped count, per-display normalization (the
wallpaper name and picture with and without the optional Release 2 fields),
and one-display commands through `ctl on <connector> <verb>`.

Both launch paths cover callback timeouts, status exit 75, the old app's exact
timeout text, eventual readiness, and one-time replay after confirmed absence.
Preparation exit 75 still fails closed. Health-persistence failures retain the
runtime/menu with keyed backoff; stale status is explicit in widget and panel.
Timed-out mutations are never replayed. The app repository additionally tests
the real client deadline and cold-starts this companion in its desktop VM.

## Fixture matrix

`companion_fixtures.py` holds 12 fixtures. Eight are runtime states: two
outputs, stale status, one wallpaper on both displays, separate displays in a
mixed state, your pick, battery pause, a skipped wallpaper, and a playback
error. Four are keep-alive states, each with the unit as `systemctl show`
reports it and any app lock held: starting, restarting with backoff, a
configuration error, and an upgrade in progress. A missing unit starts the
service directly, which the service tests cover.
`test_panel_matrix.py` (run by `test_thin_client.py`) drives each through the
real `service.luau` against a fake systemctl and lock table. It then renders
the published state with the real `panel.luau` and `widget.luau`. It checks the wording (no
"following schedule" for a mixed pair), presses the banners, scope switch,
transport and playlist rows, and checks every command sent, including the
connector. It also opens the right-click menus and reads the hover tooltips.
Set `WIO_PANEL_DUMP=<dir>` to also write each opened panel as an indented
text tree. `luau_modules.py` gives the mock host a `require` for `lib/*.luau`.

The same fixtures drive the VM preview, `nix build -L path:.#vm-preview-companion`,
which renders the real panel in a disposable guest; see `tests/vm/README.md`.

Theme role strings are passed through to Noctalia. Verifying an actual scheme
change requires a host integration test with the widgets and panels kept open;
the mock host does not claim to test Noctalia's color invalidation.
