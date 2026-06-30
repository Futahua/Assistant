"""Summarize agent_telemetry.jsonl into the Task 8 pain-point answer.

Run:  python analyze_telemetry.py [path/to/agent_telemetry.jsonl]

Reports, across all recorded /web-do runs:
  - where wall-clock goes (LLM reasoning vs page I/O / waits)
  - how many steps took the fast deterministic path vs the remote LLM
  - the per-LLM-call latency breakdown (subprocess spawn+run vs polling)
This tells us whether the pain is LATENCY (slow per-step LLM), COST (many LLM
steps), or FAILURE (loops / bad outcomes) — before deciding to add a local model.
"""
import json
import sys
from pathlib import Path
from statistics import mean, median


def _pct(part, whole):
    return round(100 * part / whole, 1) if whole else 0.0


def main(path: Path) -> None:
    if not path.exists():
        print(f"No telemetry file at {path}.")
        print("Enable with AGENT_TELEMETRY=1 in the bridge/openclaw env, then run /web-do tasks.")
        return

    runs, steps, calls = [], [], []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except Exception:
            continue
        kind = rec.get("kind")
        if kind == "run":
            runs.append(rec)
        elif kind == "step":
            steps.append(rec)
        elif kind == "llm_call":
            calls.append(rec)

    print("=" * 64)
    print(f"AGENT TELEMETRY SUMMARY  ({path.name})")
    print("=" * 64)
    print(f"runs={len(runs)}  llm_steps_logged={len(steps)}  llm_calls={len(calls)}")
    if not runs and not calls:
        print("No data yet. Run some /web-do tasks with telemetry enabled.")
        return

    # ---- Run-level: outcomes, wall-time, det vs llm split -----------------
    if runs:
        outcomes = {}
        for r in runs:
            outcomes[r.get("outcome", "?")] = outcomes.get(r.get("outcome", "?"), 0) + 1
        tot = [r.get("total_s", 0) for r in runs]
        det = sum(r.get("det_steps", 0) for r in runs)
        llm = sum(r.get("llm_steps", 0) for r in runs)
        allsteps = det + llm
        llm_wall = [r.get("llm_pct_of_wall", 0) for r in runs]

        print("\n-- RUN OUTCOMES --")
        for k, v in sorted(outcomes.items()):
            print(f"   {k:10s}: {v}")
        print("\n-- WALL-CLOCK PER RUN (s) --")
        print(f"   mean={mean(tot):.1f}  median={median(tot):.1f}  max={max(tot):.1f}")
        print("\n-- STEP PATH SPLIT (the COST signal) --")
        print(f"   deterministic (fast/local): {det:4d}  ({_pct(det, allsteps)}%)")
        print(f"   remote LLM (slow/paid):     {llm:4d}  ({_pct(llm, allsteps)}%)")
        print(f"\n-- LLM SHARE OF WALL-TIME (the LATENCY signal) --")
        print(f"   mean {mean(llm_wall):.0f}% of each run is spent in remote LLM calls")

    # ---- Call-level: where each LLM call's time goes ----------------------
    if calls:
        ok = [c for c in calls if c.get("ok")]
        tots = [c.get("total_s", 0) for c in ok]
        subs = [c["subproc_s"] for c in ok if c.get("subproc_s") is not None]
        polls = [c["poll_s"] for c in ok if c.get("poll_s") is not None]
        paths = {}
        for c in calls:
            paths[c.get("path")] = paths.get(c.get("path"), 0) + 1

        print("\n-- PER LLM CALL LATENCY (the bottleneck breakdown) --")
        if tots:
            print(f"   total/call:   mean={mean(tots):.1f}s  median={median(tots):.1f}s  max={max(tots):.1f}s")
        if subs:
            print(f"   subprocess:   mean={mean(subs):.1f}s  (session-create + opencode.exe run)")
        if polls:
            print(f"   polling:      mean={mean(polls):.1f}s  (>=2s floor per poll)")
        print(f"   answer paths: {paths}")

    # ---- The verdict ------------------------------------------------------
    print("\n" + "=" * 64)
    print("READ:")
    if calls and ok and mean(tots) > 6:
        print(f"  * LATENCY pain: ~{mean(tots):.0f}s PER remote reasoning step.")
        if subs and mean(subs) > 2:
            print(f"    - {_pct(mean(subs), mean(tots))}% of that is subprocess spawn/run overhead,")
            print(f"      not inference -> a warm local model would cut this hard.")
    if runs and llm and det:
        print(f"  * COST pain: {_pct(llm, allsteps)}% of steps pay the remote LLM.")
    if runs and outcomes.get("failed", 0) + outcomes.get("blocked", 0) > 0:
        bad = outcomes.get("failed", 0) + outcomes.get("blocked", 0)
        print(f"  * RELIABILITY: {bad}/{len(runs)} runs failed/blocked.")
    print("=" * 64)


if __name__ == "__main__":
    default = Path(__file__).resolve().parent / "downloads" / "agent_telemetry.jsonl"
    p = Path(sys.argv[1]) if len(sys.argv) > 1 else default
    main(p)
