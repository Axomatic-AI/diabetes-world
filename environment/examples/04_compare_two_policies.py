"""Compare treatment sequences on the same patient from the same starting point, then on several patients.

compare() plays each sequence on its own copy (fork) of the episode, so all branches face the same meals and noise.

Run:  python 04_compare_two_policies.py
"""
from diabetesworld import DiabetesWorld

PLANS = {
    "maintain": ["MAINTAIN"] * 28,
    "basal_up": ["BASAL_UP"] * 28,
    "cover_up": ["MEAL_COVER_UP"] * 28,
}


def table(rows):
    print(f"{'patient':<12}{'plan':<10}{'time 70-180':>12}{'below 70':>10}{'below 54':>10}{'above 180':>11}{'mean':>8}")
    for pid, plan, m in rows:
        print(f"{pid:<12}{plan:<10}{m['tir_70_180']:>12.3f}{m['tbr_lt70']:>10.3f}{m['tbr_lt54']:>10.3f}"
              f"{m['tar_gt180']:>11.3f}{m['mean_mg_dl']:>8.1f}")


env = DiabetesWorld()
rows = []
for pid in ("dw-t1d-001", "dw-t1d-002", "dw-t1d-003"):
    env.reset(pid)
    branches = env.compare(PLANS)
    assert env.status.turn == 0                     # the original episode did not move
    for plan, result in branches.items():
        rows.append((pid, plan, result["metrics"]["observed_cgm"]))
table(rows)

print("\nPer plan, mean over the three patients:")
for plan in PLANS:
    sel = [m for _, p, m in rows if p == plan]
    print(f"  {plan:<10} time in range {sum(m['tir_70_180'] for m in sel) / len(sel):.3f}, "
          f"below 70 {sum(m['tbr_lt70'] for m in sel) / len(sel):.3f}")
print("\nRead time in range and time below 70 together: a plan can raise one by worsening the other.")
env.close()
print("EXAMPLE_OK 04")
