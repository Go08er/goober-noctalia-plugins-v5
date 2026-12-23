# Hydra Update Examiner tests

```bash
python3 hydra-update-examiner/tests/test_hydra.py
```

runs the service, the panel and the widget together on the stand-in host in
`host.luau`, with the standalone `luau` runtime from `PATH` (or `$LUAU`). The
stand-in answers every request itself, so nothing contacts Hydra. The script a
terminal gets for Update, Clean and Optimize runs in terminals of its own, with
a made-up home, a stand-in `noctalia` command and each of bash, zsh and fish
that is on `PATH`. `fixtures/evals.html` is the top
of a real evaluation list, saved in December 2026; the tests change its numbers.

What only a real host can show, such as the HTTPS requests, the settings, how
the panel looks, a real terminal and hot reload, is covered by the VM tests in
`tests/vm/`.
