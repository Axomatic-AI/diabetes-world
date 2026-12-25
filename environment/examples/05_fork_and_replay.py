"""Save a trajectory, branch an episode at a decision point, and replay a recorded run.

Run:  python 05_fork_and_replay.py
"""
import json

from diabetesworld import DiabetesWorld

env = DiabetesWorld()
env.reset("dw-t1d-004")
for action in ("BASAL_UP", "MAINTAIN", "MEAL_COVER_UP", "MAINTAIN"):
    env.step(action)
print("Played 4 decisions; turn", env.status.turn)

# A fork is an independent copy at this decision. Both futures contain the same meals and sensor noise.
branch = env.fork()
for _ in range(24):
    env.step("MAINTAIN")
    branch.step("BASAL_DOWN")
for name, e in (("maintain", env), ("basal_down", branch)):
    m = e.metrics()["observed_cgm"]
    print(f"  branch {name:<10} done={e.done}  time in range {m['tir_70_180']:.3f}  below 70 {m['tbr_lt70']:.3f}")

# A trajectory is plain JSON. Write it, read it back, and replay it in a new environment.
saved = json.loads(json.dumps(env.export_trajectory()))
print("\nSaved trajectory:", saved["schema"], "|", len(saved["actions"]), "actions |", len(saved["steps"]), "steps")
again = DiabetesWorld().replay(saved)
r = again.replay_result
print("Replay identical:", r["identical"], "| same platform:", r["same_platform"], "| differs in a discrete value:",
      r["discrete_differs"], "| largest float difference:", r["max_abs_difference"])
assert again.export_trajectory()["actions"] == saved["actions"]

# Replaying a list of actions on the current patient is the same idea without a file.
head = env.replay(saved["actions"][:4])
print("Replayed the first 4 actions: turn", head.status.turn, "| not done:", not head.done)
env.close()
print("EXAMPLE_OK 05")
