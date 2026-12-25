"""Play a whole 14-day episode (28 decisions) with one action and print the outcome summary.

Run:  python 03_full_14_day_simulation.py
"""
from diabetesworld import DiabetesWorld

env = DiabetesWorld()
obs = env.reset("dw-t1d-001")
print("Patient:", env.patient_id, "| first block mean:", round(obs["last_block_summary"]["mean"], 1), "mg/dL")

day_means = []
while not env.done:
    result = env.step("MAINTAIN")
    if result.status.turn % 2 == 0:                # two decisions make one day
        recent = result.observation["visible_history"][-1]["mean"], result.observation["last_block_summary"]["mean"]
        day_means.append(round(sum(recent) / 2, 1))
print("Mean glucose per day (mg/dL):", day_means)
print("Ended:", result.status.terminal_reason, "after", result.status.turn, "decisions")

m = env.metrics()["observed_cgm"]
print("\nOutcome (sensor readings):")
for key in ("n", "mean_mg_dl", "sd_mg_dl", "tir_70_180", "tbr_lt70", "tbr_lt54", "tar_gt180", "tar_gt250"):
    print(f"  {key:<11} {round(m[key], 3) if isinstance(m[key], float) else m[key]}")

try:
    env.step("MAINTAIN")
except Exception as e:                              # after the end, a step is refused
    print("\nStep after the end:", type(e).__name__, e.code)

trajectory = env.export_trajectory()
print("Trajectory keys:", list(trajectory))
print("Sensor series length:", len(trajectory["observed_cgm_mg_dl"]), "at", trajectory["grid_minutes"], "minutes")
env.close()
print("EXAMPLE_OK 03")
