# Test fixtures

`hydra-channel-progress.baseline` is the helper as it was before the cache and
request-budget refactor. It is a byte-for-byte copy of Git blob
`6c6b255f09836afc3543c479341bf54f15d5d6fb`, which is the helper in commit
`9be750a` and in the orphaned commit `8fc866d`.

The parity tests and `compare_live.py` run it as the reference implementation.
It is kept here so those tools work in a shallow clone or a `git archive`
export. The plugin never runs it, and it is not maintained: do not fix or
reformat it. `test_request_budget.py` checks its blob hash.
