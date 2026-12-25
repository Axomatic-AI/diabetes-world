"""A simple rule-based agent run over several stored cases with run_episodes, writing JSON Lines.

The rule reads only the observation a doctor would see. The output file is written to the current directory
(or to the path given as the first argument).

Run:  python 06_scripted_agent.py [output.jsonl]
"""
import json
import sys

from diabetesworld import DiabetesWorld, run_episodes

IDS = ["dw-t1d-001", "dw-t1d-005", "dw-t1d-010", "dw-t1d-015", "dw-t1d-020", "dw-t1d-027"]
OUT = sys.argv[1] if len(sys.argv) > 1 else "scripted_agent_results.jsonl"


def agent(observation, report, status):
    """Cut basal after lows, add meal cover after long highs, otherwise keep the setting."""
    block = observation["last_block_summary"]
    available = observation["available_actions"]
    if block["tbr"] is not None and block["tbr"] > 0.04 and available["BASAL_DOWN"]["effective"]:
        return "BASAL_DOWN"
    if block["tar"] is not None and block["tar"] > 0.40 and available["MEAL_COVER_UP"]["effective"]:
        return "MEAL_COVER_UP"
    return "MAINTAIN"


def maintain(observation, report, status):
    return "MAINTAIN"


results = run_episodes(agent, IDS, out=OUT)
baseline = run_episodes(maintain, IDS)

print(f"{'patient':<12}{'agent TIR':>10}{'agent <70':>10}{'keep TIR':>10}{'keep <70':>10}  decisions")
for r, b in zip(results, baseline):
    a, k = r["metrics"]["observed_cgm"], b["metrics"]["observed_cgm"]
    print(f"{r['patient_id']:<12}{a['tir_70_180']:>10.3f}{a['tbr_lt70']:>10.3f}{k['tir_70_180']:>10.3f}"
          f"{k['tbr_lt70']:>10.3f}  {len(r['actions'])}")
mean = lambda rs, key: sum(x["metrics"]["observed_cgm"][key] for x in rs) / len(rs)    # noqa: E731
print(f"{'mean':<12}{mean(results, 'tir_70_180'):>10.3f}{mean(results, 'tbr_lt70'):>10.3f}"
      f"{mean(baseline, 'tir_70_180'):>10.3f}{mean(baseline, 'tbr_lt70'):>10.3f}")

with open(OUT, encoding="utf-8") as f:
    lines = [json.loads(line) for line in f]
print(f"\n{len(lines)} JSON lines written to {OUT}; first line keys: {list(lines[0])[:6]} ...")
rerun = run_episodes(agent, IDS)
print("Rerun identical:", [r["actions"] for r in rerun] == [r["actions"] for r in results])
print("EXAMPLE_OK 06")
