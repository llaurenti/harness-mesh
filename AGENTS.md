# Harness Mesh — agent instructions

Follow [CONSTITUTION.md](CONSTITUTION.md) first, then start with [HANDOFF.md](HANDOFF.md) and [docs/README.md](docs/README.md).

Umbrella workspace for four orthogonal pillars. Each pillar is a standalone AGPL-3.0-or-later Git repository, ignored by this umbrella repo:

- `agent-bus/` — messaging, discovery, fenced leases, causal audit DAG, stdio MCP
- `agent-harness/` — cell lifecycle, manifests, drivers, guardrails, kill switch, budgets
- `agent-memory/` — durable Markdown vault, secret-scrub gate, FTS5/RRF index, scope ACLs, stdio MCP
- `agent-sandbox/` — isolation plane (greenfield, not yet created)

## Engineering rules

1. **Inside-out Hexagonal (Ports & Adapters):** `domain` (pure frozen dataclasses, invariants, typed errors) -> `ports` (`typing.Protocol`) -> `services` (deterministic use cases) -> `adapters/` -> thin `cli` + `bin/<tool>` shim. Each layer may be a module or a package.
2. **Python 3.12+ standard library only.** No third-party Python packages in any pillar (including vector retrieval: stdlib `urllib` to a local embedding server + SQLite/stdlib math).
3. **TDD on real invariants.** Every spec claim maps to an automated test in a claim-to-test matrix: domain invariants, security/fencing/ACL boundaries, regressions for real bugs. No filler getter/setter tests.
4. **Spec before code.** For a new pillar or milestone, write `docs/NN-<name>-spec.md` (purpose, invariants, interfaces, verification matrix) and agree on it first.
5. **No PII, secrets, or private paths** in code, tests, docs, or examples. Use repo-relative paths.
6. **Keep the architecture navigator in sync.** Whenever pillars, dev cells, specs, or roadmap milestones change meaningfully, update [docs/navigator/topology.json](docs/navigator/topology.json) and verify via `./bin/docs-nav --summary`.

## Running tests

```bash
python3 scripts/check_invariants.py   # full gate: invariants + every pillar's tests, zero unallowlisted skips
PYTHONPATH=agent-harness/src python3 -m unittest discover -s agent-harness/tests
PYTHONPATH=agent-bus/src python3 -m unittest discover -s agent-bus/tests
PYTHONPATH=agent-memory/src python3 -m unittest discover -s agent-memory/tests
```
