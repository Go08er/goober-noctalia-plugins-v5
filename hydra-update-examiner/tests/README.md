# Hydra Update Examiner tests

```bash
python3 hydra-update-examiner/tests/test_hydra.py
```

runs `service.luau` and `lib/hydra.luau` on the stand-in host in `host.luau`,
with the standalone `luau` runtime from `PATH` (or `$LUAU`). The stand-in answers
every request itself, so nothing contacts Hydra. `fixtures/evals.html` is the top
of a real evaluation list, saved in December 2026; the tests change its numbers.

What only a real host can show, such as the HTTPS requests, the settings, the
panel and hot reload, is covered by the VM tests in `tests/vm/`.
