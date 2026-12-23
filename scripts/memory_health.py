#!/usr/bin/env python3
"""0-token memory health telemetry joiner (Stage 2C, MD-I6, MD-10).

Joins `agent-memory stats --json` + `agents/var/audit.jsonl` + `var/bus.sqlite`
to flag dead-weight notes and bounce-correlated notes.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
_TRACE_DETAIL_RE = re.compile(r"\btrace=([A-Za-z0-9_.-]+)\b")


def _load_memory_stats(
    memory_bin: Path,
    *,
    vault: Path | None,
    index: Path | None,
    usage_log: Path | None,
    read_scopes: tuple[str, ...],
    limit: int,
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    warnings: list[str] = []
    if not memory_bin.is_file():
        return ({}, [f"agent-memory binary not found: {memory_bin}"])
    cmd = [str(memory_bin), "--json"]
    if vault is not None:
        cmd.extend(["--vault", str(vault)])
    if index is not None:
        cmd.extend(["--index", str(index)])
    if usage_log is not None:
        cmd.extend(["--usage-log", str(usage_log)])
    for scope in read_scopes or ("memory://*",):
        cmd.extend(["--read-scope", scope])
    cmd.extend(["stats", "--limit", str(limit)])
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
    if proc.returncode != 0:
        err = " ".join(proc.stderr.strip().splitlines())[:180] or f"exit {proc.returncode}"
        return ({}, [f"agent-memory stats failed: {err}"])
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return ({}, [f"agent-memory stats invalid JSON: {exc.msg}"])
    rows = payload.get("stats") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return ({}, ["agent-memory stats missing 'stats' list"])
    by_uri: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict) or not row.get("uri"):
            continue
        uri = str(row["uri"])
        by_uri[uri] = {
            "uri": uri,
            "inject_count": int(row.get("inject_count") or 0),
            "fetch_count": int(row.get("fetch_count") or 0),
            "cite_count": int(row.get("cite_count") or 0),
            "last_used_at": str(row.get("last_used_at") or ""),
        }
    return (by_uri, warnings)


def _load_audit_events(
    audit_file: Path,
) -> tuple[
    dict[str, set[str]],
    dict[str, dict[str, set[str]]],
    dict[tuple[str, str], set[tuple[str, str]]],
    dict[str, int],
    list[str],
]:
    trace_to_uris: dict[str, set[str]] = {}
    trace_agent_uris: dict[str, dict[str, set[str]]] = {}
    audit_actor_regimes: dict[tuple[str, str], set[tuple[str, str]]] = {}
    audit_injects: dict[str, int] = {}
    warnings: list[str] = []
    if not audit_file.is_file():
        return (trace_to_uris, trace_agent_uris, audit_actor_regimes, audit_injects, warnings)
    for lineno, raw in enumerate(audit_file.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            warnings.append(f"audit line {lineno} skipped: {exc.msg}")
            continue
        if not isinstance(row, dict):
            continue
        agent_id = str(row.get("agent_id") or "").strip()
        trace_id = str(row.get("trace_id") or "").strip()
        if not trace_id:
            m = _TRACE_DETAIL_RE.search(str(row.get("detail") or ""))
            if m:
                trace_id = m.group(1)
        model = str(row.get("model") or "").strip()
        if trace_id and agent_id and model:
            driver = str(row.get("driver") or "unknown").strip() or "unknown"
            audit_actor_regimes.setdefault((trace_id, agent_id), set()).add((driver, model))
        uris = [str(u) for u in (row.get("injected_memory_uris") or ()) if isinstance(u, str) and u.startswith("memory://")]
        if not uris:
            continue
        for uri in uris:
            audit_injects[uri] = audit_injects.get(uri, 0) + 1
        if trace_id:
            trace_to_uris.setdefault(trace_id, set()).update(uris)
            if agent_id:
                trace_agent_uris.setdefault(trace_id, {}).setdefault(agent_id, set()).update(uris)
    return (trace_to_uris, trace_agent_uris, audit_actor_regimes, audit_injects, warnings)


def _is_verifier_bounce(from_actor: str, kind: str, payload_summary: str) -> bool:
    if kind != "task":
        return False
    if not (from_actor.endswith("/dev-verifier") or from_actor.endswith("/memory-verifier")):
        return False
    try:
        parsed = json.loads(payload_summary)
    except json.JSONDecodeError:
        return False
    return isinstance(parsed, dict) and parsed.get("verdict") == "FAILED"


def _actor_agent_id(from_actor: str) -> str:
    if from_actor.startswith("cell:") and "/" in from_actor:
        return from_actor.rsplit("/", 1)[-1].strip()
    return ""


def _parse_regime(telemetry_json: str) -> tuple[str, str] | None:
    try:
        tel = json.loads(telemetry_json or "{}")
    except json.JSONDecodeError:
        return None
    if not isinstance(tel, dict):
        return None
    model = str(tel.get("model") or "").strip()
    if not model:
        return None
    driver = str(tel.get("driver") or "unknown").strip() or "unknown"
    return (driver, model)


def _load_bus_traces(
    bus_db: Path,
    trace_to_uris: dict[str, set[str]],
) -> tuple[
    dict[str, bool],
    dict[str, set[tuple[str, str]]],
    dict[tuple[str, str], set[tuple[str, str]]],
    list[str],
]:
    trace_bounced: dict[str, bool] = {}
    trace_regimes: dict[str, set[tuple[str, str]]] = {}
    bus_actor_regimes: dict[tuple[str, str], set[tuple[str, str]]] = {}
    warnings: list[str] = []
    if not bus_db.is_file():
        return (trace_bounced, trace_regimes, bus_actor_regimes, warnings)
    conn = sqlite3.connect(f"file:{bus_db}?mode=ro", uri=True, timeout=5.0)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT trace_id, from_actor, kind, payload_summary,
                   context_uris_json, telemetry_json, status, attempt_count, dead_letter_reason
            FROM envelopes
            """
        )
        for row in rows:
            tid = str(row["trace_id"] or "").strip()
            if not tid:
                continue
            from_actor = str(row["from_actor"] or "")
            bounced = (
                str(row["status"] or "") == "dead_letter"
                or int(row["attempt_count"] or 0) > 1
                or bool(str(row["dead_letter_reason"] or "").strip())
                or _is_verifier_bounce(
                    from_actor,
                    str(row["kind"] or ""),
                    str(row["payload_summary"] or ""),
                )
            )
            trace_bounced[tid] = trace_bounced.get(tid, False) or bounced
            regime = _parse_regime(str(row["telemetry_json"] or "{}"))
            if regime is not None:
                trace_regimes.setdefault(tid, set()).add(regime)
                actor_agent = _actor_agent_id(from_actor)
                if actor_agent:
                    bus_actor_regimes.setdefault((tid, actor_agent), set()).add(regime)
            try:
                ctx_list = json.loads(str(row["context_uris_json"] or "[]"))
            except json.JSONDecodeError:
                ctx_list = []
            if isinstance(ctx_list, list):
                for item in ctx_list:
                    uri = item.get("uri") if isinstance(item, dict) else item
                    if isinstance(uri, str) and uri.startswith("memory://"):
                        trace_to_uris.setdefault(tid, set()).add(uri)
    except sqlite3.Error as exc:
        warnings.append(f"bus.sqlite query error: {exc}")
    finally:
        conn.close()
    return (trace_bounced, trace_regimes, bus_actor_regimes, warnings)


def _is_elevated(rate: float, baseline: float, bounce_ratio: float) -> bool:
    return rate > baseline and (
        baseline == 0.0 or rate >= baseline * bounce_ratio or (rate - baseline) >= 0.25
    )


def _compute_regime_bounces(
    *,
    trace_bounced: dict[str, bool],
    trace_to_uris: dict[str, set[str]],
    trace_agent_uris: dict[str, dict[str, set[str]]],
    trace_regimes: dict[str, set[tuple[str, str]]],
    bus_actor_regimes: dict[tuple[str, str], set[tuple[str, str]]],
    audit_actor_regimes: dict[tuple[str, str], set[tuple[str, str]]],
    bounce_ratio: float,
    min_trace_samples: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    regime_totals: dict[tuple[str, str], int] = {}
    regime_bounced: dict[tuple[str, str], int] = {}
    for tid, is_bounced in trace_bounced.items():
        regimes = set(trace_regimes.get(tid, ()))
        if not regimes:
            for (a_tid, _), a_regs in audit_actor_regimes.items():
                if a_tid == tid:
                    regimes.update(a_regs)
        for regime in regimes:
            regime_totals[regime] = regime_totals.get(regime, 0) + 1
            if is_bounced:
                regime_bounced[regime] = regime_bounced.get(regime, 0) + 1

    uri_regime_totals: dict[tuple[str, tuple[str, str]], int] = {}
    uri_regime_bounced: dict[tuple[str, tuple[str, str]], int] = {}
    for tid, is_bounced in trace_bounced.items():
        seen_pairs: set[tuple[str, tuple[str, str]]] = set()
        covered_uris: set[str] = set()
        fallback_regs = set(trace_regimes.get(tid, ()))
        for agent_id, uris in trace_agent_uris.get(tid, {}).items():
            actor_regs = (
                bus_actor_regimes.get((tid, agent_id))
                or audit_actor_regimes.get((tid, agent_id))
                or fallback_regs
            )
            if not actor_regs:
                continue
            covered_uris.update(uris)
            for uri in uris:
                for regime in actor_regs:
                    seen_pairs.add((uri, regime))
        for uri in trace_to_uris.get(tid, set()) - covered_uris:
            for regime in fallback_regs:
                seen_pairs.add((uri, regime))
        for pair in seen_pairs:
            uri_regime_totals[pair] = uri_regime_totals.get(pair, 0) + 1
            if is_bounced:
                uri_regime_bounced[pair] = uri_regime_bounced.get(pair, 0) + 1

    regime_baselines = [
        {
            "driver": driver,
            "model": model,
            "trace_count": regime_totals[(driver, model)],
            "bounced_trace_count": regime_bounced.get((driver, model), 0),
            "baseline_bounce_rate": round(regime_bounced.get((driver, model), 0) / regime_totals[(driver, model)], 4),
        }
        for driver, model in sorted(regime_totals)
    ]

    candidates: list[dict[str, Any]] = []
    for uri, regime in sorted(uri_regime_totals):
        u_total = uri_regime_totals[(uri, regime)]
        u_bounced = uri_regime_bounced.get((uri, regime), 0)
        if u_total < min_trace_samples or u_bounced < 2:
            continue
        r_total = regime_totals.get(regime, 0)
        r_base = (regime_bounced.get(regime, 0) / r_total) if r_total > 0 else 0.0
        u_rate = u_bounced / u_total
        if not _is_elevated(u_rate, r_base, bounce_ratio):
            continue
        other_regimes = [
            {
                "driver": o_reg[0],
                "model": o_reg[1],
                "trace_count": o_total,
                "bounced_trace_count": uri_regime_bounced.get((o_uri, o_reg), 0),
                "bounce_rate": round(uri_regime_bounced.get((o_uri, o_reg), 0) / o_total, 4),
            }
            for (o_uri, o_reg), o_total in sorted(uri_regime_totals.items())
            if o_uri == uri and o_reg != regime and o_total >= min_trace_samples
        ]
        candidates.append(
            {
                "uri": uri,
                "driver": regime[0],
                "model": regime[1],
                "trace_count": u_total,
                "bounced_trace_count": u_bounced,
                "bounce_rate": round(u_rate, 4),
                "regime_baseline_bounce_rate": round(r_base, 4),
                "other_regimes": other_regimes,
                "recommendation": "audit_for_regime_specific_regression",
            }
        )
    candidates.sort(key=lambda item: (-item["bounce_rate"], -item["bounced_trace_count"], item["uri"], item["model"]))
    return (regime_baselines, candidates)


def compute_memory_health(
    *,
    bus_db: Path,
    audit_file: Path,
    memory_bin: Path,
    vault: Path | None = None,
    index: Path | None = None,
    usage_log: Path | None = None,
    read_scopes: tuple[str, ...] = ("memory://*",),
    min_injects: int = 10,
    bounce_ratio: float = 1.5,
    min_trace_samples: int = 2,
    limit: int = 500,
) -> dict[str, Any]:
    """Join memory usage stats, audit log injections, and bus trace outcomes."""
    stats_by_uri, w_stats = _load_memory_stats(
        memory_bin,
        vault=vault,
        index=index,
        usage_log=usage_log,
        read_scopes=read_scopes,
        limit=limit,
    )
    trace_to_uris, trace_agent_uris, audit_actor_regimes, audit_injects, w_audit = _load_audit_events(audit_file)
    trace_bounced, trace_regimes, bus_actor_regimes, w_bus = _load_bus_traces(bus_db, trace_to_uris)
    warnings = [*w_stats, *w_audit, *w_bus]

    all_uris = set(stats_by_uri) | set(audit_injects)
    dead_weight: list[dict[str, Any]] = []
    for uri in sorted(all_uris):
        st = stats_by_uri.get(uri, {})
        inject_count = max(int(st.get("inject_count", 0)), audit_injects.get(uri, 0))
        fetch_count = int(st.get("fetch_count", 0))
        cite_count = int(st.get("cite_count", 0))
        if inject_count >= min_injects and (fetch_count + cite_count) == 0:
            dead_weight.append(
                {
                    "uri": uri,
                    "inject_count": inject_count,
                    "fetch_count": fetch_count,
                    "cite_count": cite_count,
                    "last_used_at": str(st.get("last_used_at", "")),
                    "recommendation": "demote_from_index_or_supersede",
                }
            )
    dead_weight.sort(key=lambda item: (-item["inject_count"], item["uri"]))

    total_traces = len(trace_bounced)
    bounced_traces = sum(1 for v in trace_bounced.values() if v)
    baseline_rate = (bounced_traces / total_traces) if total_traces > 0 else 0.0

    uri_trace_totals: dict[str, int] = {}
    uri_trace_bounced: dict[str, int] = {}
    for tid, uris in trace_to_uris.items():
        if tid not in trace_bounced:
            continue
        is_bounced = trace_bounced[tid]
        for uri in uris:
            uri_trace_totals[uri] = uri_trace_totals.get(uri, 0) + 1
            if is_bounced:
                uri_trace_bounced[uri] = uri_trace_bounced.get(uri, 0) + 1

    bounce_correlated: list[dict[str, Any]] = []
    for uri in sorted(uri_trace_totals):
        u_total = uri_trace_totals[uri]
        u_bounced = uri_trace_bounced.get(uri, 0)
        if u_total < min_trace_samples or u_bounced < 2:
            continue
        u_rate = u_bounced / u_total
        if _is_elevated(u_rate, baseline_rate, bounce_ratio):
            bounce_correlated.append(
                {
                    "uri": uri,
                    "trace_count": u_total,
                    "bounced_trace_count": u_bounced,
                    "bounce_rate": round(u_rate, 4),
                    "baseline_bounce_rate": round(baseline_rate, 4),
                    "recommendation": "audit_for_stale_or_harmful_context",
                }
            )
    bounce_correlated.sort(key=lambda item: (-item["bounce_rate"], -item["bounced_trace_count"], item["uri"]))

    regime_baselines, regime_bounces = _compute_regime_bounces(
        trace_bounced=trace_bounced,
        trace_to_uris=trace_to_uris,
        trace_agent_uris=trace_agent_uris,
        trace_regimes=trace_regimes,
        bus_actor_regimes=bus_actor_regimes,
        audit_actor_regimes=audit_actor_regimes,
        bounce_ratio=bounce_ratio,
        min_trace_samples=min_trace_samples,
    )

    return {
        "total_uris_seen": len(all_uris),
        "total_traces": total_traces,
        "bounced_traces": bounced_traces,
        "baseline_bounce_rate": round(baseline_rate, 4),
        "min_injects": min_injects,
        "dead_weight_candidates": dead_weight,
        "bounce_correlated_candidates": bounce_correlated,
        "regime_baselines": regime_baselines,
        "regime_bounce_candidates": regime_bounces,
        "warnings": warnings,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="0-token memory health telemetry joiner.")
    parser.add_argument("--bus-db", type=Path, default=ROOT / "var" / "bus.sqlite")
    parser.add_argument("--audit-file", type=Path, default=ROOT / "agents" / "var" / "audit.jsonl")
    parser.add_argument("--memory-bin", type=Path, default=ROOT / "agent-memory" / "bin" / "agent-memory")
    parser.add_argument("--vault", type=Path, default=None)
    parser.add_argument("--index", type=Path, default=None)
    parser.add_argument("--usage-log", type=Path, default=None)
    parser.add_argument("--read-scope", action="append", default=[], dest="read_scopes")
    parser.add_argument("--min-injects", type=int, default=10)
    parser.add_argument("--bounce-ratio", type=float, default=1.5)
    parser.add_argument("--min-trace-samples", type=int, default=2)
    parser.add_argument("--limit", type=int, default=500)
    parser.add_argument("--json", action="store_true", default=False)
    args = parser.parse_args(argv)

    report = compute_memory_health(
        bus_db=args.bus_db.resolve(),
        audit_file=args.audit_file.resolve(),
        memory_bin=args.memory_bin.resolve(),
        vault=args.vault.resolve() if args.vault else None,
        index=args.index.resolve() if args.index else None,
        usage_log=args.usage_log.resolve() if args.usage_log else None,
        read_scopes=tuple(args.read_scopes) if args.read_scopes else ("memory://*",),
        min_injects=args.min_injects,
        bounce_ratio=args.bounce_ratio,
        min_trace_samples=args.min_trace_samples,
        limit=args.limit,
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(
            f"uris={report['total_uris_seen']} traces={report['total_traces']} "
            f"bounced={report['bounced_traces']} baseline={report['baseline_bounce_rate']:.2%} "
            f"dead_weight={len(report['dead_weight_candidates'])} "
            f"bounce_correlated={len(report['bounce_correlated_candidates'])} "
            f"regime_bounce={len(report['regime_bounce_candidates'])}"
        )
        for item in report["dead_weight_candidates"]:
            print(f"  DEAD_WEIGHT {item['uri']} injects={item['inject_count']} fetches={item['fetch_count']} cites={item['cite_count']}")
        for item in report["bounce_correlated_candidates"]:
            print(f"  BOUNCE_CORR {item['uri']} rate={item['bounce_rate']:.2%} ({item['bounced_trace_count']}/{item['trace_count']})")
        for item in report["regime_bounce_candidates"]:
            contrast = ""
            if item["other_regimes"]:
                parts = [
                    f"{o['driver']}/{o['model']}={o['bounce_rate']:.0%}({o['bounced_trace_count']}/{o['trace_count']})"
                    for o in item["other_regimes"]
                ]
                contrast = " vs " + ", ".join(parts)
            print(
                f"  BOUNCE_REGIME {item['uri']} [{item['driver']}/{item['model']}] "
                f"rate={item['bounce_rate']:.2%} ({item['bounced_trace_count']}/{item['trace_count']}) "
                f"regime_base={item['regime_baseline_bounce_rate']:.2%}{contrast}"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
