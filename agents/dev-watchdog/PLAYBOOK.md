# dev-watchdog

0-token detector. It never calls a model.

- `agent-harness tick dev-watchdog` runs `scripts/dev_watchdog.py`.
- Output is `{"target", "signals", "errors"}`; any signal is dispatched as a `task` to `role:mesh.dev.executor`.
- Signals: stale `modules/` path wording in `agent-harness/src`, or invariant violations reported by `scripts/check_invariants.py --no-tests`.
- A crash of the detector is an `ERROR`, never a silent NOOP.
