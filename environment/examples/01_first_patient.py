"""Open one stored synthetic patient, read the patient report and make one decision.

Run:  python 01_first_patient.py
"""
from diabetesworld import DiabetesWorld

env = DiabetesWorld()

# The library holds stored synthetic patients. Filters narrow the list; an id picks one case.
patients = env.list_patients()
print(f"{len(patients)} stored patients; management cases: {len(env.list_patients(task='management_only'))}")
older = env.list_patients(task="management_only", age_band="60+")
print("management cases aged 60+:", [p.id for p in older])

patient = env.list_patients(task="management_only")[0]
print(f"\nPatient {patient.id}: {patient.title}")
print(patient.summary)

observation = env.reset(patient.id)               # the first observation, after a 24-hour warm-up
report = env.patient_report()
print("\nReport task:", report["task"], "| decisions:", report["decisions_total"], "every",
      report["decision_interval_hours"], "hours")
print("14-day history: mean glucose", report["baseline"]["cgm_mean_mg_dl"]["value"], "mg/dL, time in range",
      report["baseline"]["cgm_tir_70_180"]["value"])
print("Setting now:", {k: (round(v, 3) if isinstance(v, float) else v) for k, v in observation["regimen"].items()})
print("Actions:", [a.value for a in env.available_actions()])

result = env.step("BASAL_UP")                      # 12 simulated hours with a higher basal rate
print("\nAfter BASAL_UP:", result.status.applied_status, "| turn", result.status.turn, "of 28 | terminated:",
      result.terminated)
print("Block mean glucose:", round(result.observation["last_block_summary"]["mean"], 1), "mg/dL;",
      "basal level now", result.observation["regimen"]["basal_level"])
env.close()
print("EXAMPLE_OK 01")
