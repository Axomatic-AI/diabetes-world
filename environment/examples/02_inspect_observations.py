"""Look at every part of an observation: what an agent sees after each decision.

Run:  python 02_inspect_observations.py
"""
from diabetesworld import DiabetesWorld

env = DiabetesWorld()
obs = env.reset("dw-t1d-003")
print("Keys:", list(obs))

series = obs["cgm_block_series"]
missing = sum(v is None for v in series)
print(f"\ncgm_block_series: {len(series)} readings (one per 5 minutes), {missing} dropout(s), "
      f"range {min(v for v in series if v is not None):.0f} to {max(v for v in series if v is not None):.0f} mg/dL")
print("cgm_last:", obs["cgm_last"], "mg/dL")
print("trend_qualified:", {k: (round(v, 2) if isinstance(v, float) else v) for k, v in obs["trend_qualified"].items()})
print("last_block_summary:", {k: (round(v, 3) if isinstance(v, float) else v) for k, v in obs["last_block_summary"].items()})
print("regimen:", {k: (round(v, 3) if isinstance(v, float) else v) for k, v in obs["regimen"].items()})
print("clock:", obs["clock"], "| support_flags.obs_source:", obs["support_flags"]["obs_source"])
print("visible_history entries:", len(obs["visible_history"]))
print("would change something now:", [a for a, v in obs["available_actions"].items() if v["effective"]])

print("\nTwo decisions later")
for action in ("MEAL_COVER_UP", "MEAL_COVER_UP"):
    result = env.step(action)
print("status:", result.status.requested_action, result.status.applied_status, "| turn", result.status.turn)
obs = result.observation
print("clock:", obs["clock"], "| visible_history entries:", len(obs["visible_history"]))
print("treatment_history:", obs["treatment_history"])
print("action_record.reason:", result.info["action_record"]["reason"])

result = env.step("MEAL_COVER_UP")                 # the setting is at its limit: nothing changes, time still passes
print("\nThird request in the same direction:", result.status.applied_status, "| cap_hit:", result.status.cap_hit,
      "|", result.status.action_note)
env.close()
print("EXAMPLE_OK 02")
