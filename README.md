# Harness Mesh

Umbrella workspace for a decentralized, vendor-agnostic mesh of AI-agent infrastructure. It holds the architecture blueprint, the engineering constitution, the invariant gate, and the Stage 1.5 self-hosted dev cells that coordinate four orthogonal, standalone pillars.

Python 3.12+, standard library only. Licensed AGPL-3.0-or-later.

## Pillars

Each pillar is its own AGPL-3.0-or-later Git repository, ignored by this umbrella repo.

| Pillar | Bounded context | Status |
|---|---|---|
| [`agent-bus`](https://github.com/llaurenti/agent-bus) | Messaging, discovery, fenced leases, causal audit DAG, stdio MCP | v0.2 shipped |
| [`agent-harness`](https://github.com/llaurenti/agent-harness) | Cell lifecycle, manifests, drivers, guardrails, kill switch, budgets | v0.4 shipped |
| `agent-memory` | Durable Markdown vault, secret-scrub gate, FTS5/RRF index, scope ACLs, stdio MCP | v0.1 shipped |
| `agent-sandbox` | Isolation plane | Greenfield |

## Workspace setup

```bash
git clone https://github.com/llaurenti/harness-mesh.git
cd harness-mesh
git clone https://github.com/llaurenti/agent-bus.git
git clone https://github.com/llaurenti/agent-harness.git
```

The pillar directories are gitignored by the umbrella repo, so cloning them inside it does not pollute its status.

## Verify

```bash
python3 scripts/check_invariants.py --strict-sync
```

This runs the invariant checks (layering, secrets, private paths, line caps, skip allowlist) and every pillar's tests. No third-party packages are required.

## Documentation & Interactive Navigator

- `./bin/docs-nav` (or `python3 scripts/docs_navigator.py`) — launch the interactive local architecture & docs navigator (`--summary` for terminal output, `--export PATH` for a standalone HTML snapshot)
- [docs/README.md](docs/README.md) — architecture blueprint
- [CONSTITUTION.md](CONSTITUTION.md) — governing rules
- [AGENTS.md](AGENTS.md) — engineering rules for agents
- [HANDOFF.md](HANDOFF.md) — current state and roadmap
- [docs/stage-1.5-dev-cells.md](docs/stage-1.5-dev-cells.md) — self-hosted dev cells

## License

[AGPL-3.0-or-later](LICENSE).
