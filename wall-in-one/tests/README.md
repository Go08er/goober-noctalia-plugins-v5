# Wall-in-One companion tests

Run `python3 wall-in-one/tests/test_thin_client.py` from the repository root.
With Luau installed, the tests execute production entries in a mock Noctalia
host. No installed wallpaper app, live sockets, or desktop services are used.

Coverage includes direct migration/validation preflight, loaded/masked/absent
user-unit handling, fatal and slow startup failures, and opening configuration
while startup is pending. The service tests also cover the published display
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

`companion_fixtures.py` holds ten runtime-status fixtures: two outputs, stale
status, one wallpaper on both displays, separate displays in a mixed state,
your pick, battery pause, a skipped wallpaper, a playback error, service down,
and starting. `test_panel_matrix.py` (run by `test_thin_client.py`) feeds each
one through the real `service.luau`, then renders the published state with
the real `panel.luau` and `widget.luau`. It checks the wording (no
"following schedule" for a mixed pair), presses the banners, scope switch,
transport and playlist rows, and checks every command sent, including the
connector. Set `WIO_PANEL_DUMP=<dir>` to also write each opened panel as an
indented text tree.

The same fixtures drive the VM preview, `nix build -L path:.#vm-preview-companion`,
which renders the real panel in a disposable guest; see `tests/vm/README.md`.

Theme role strings are passed through to Noctalia. Verifying an actual scheme
change requires a host integration test with the widgets and panels kept open;
the mock host does not claim to test Noctalia's color invalidation.
