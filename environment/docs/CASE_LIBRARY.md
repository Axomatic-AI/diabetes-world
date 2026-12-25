# Case library

The environment ships 50 stored cases. Each case is one synthetic patient, saved with the simulation conditions used to
play it. Reading this page is optional: `list_patients()` shows the same public facts.

**Every patient is synthetic. Nothing here is medical advice.**

## Contents

| | Count |
|---|---|
| Cases | 50 |
| Distinct patients | 50 (no patient appears twice) |
| Management cases (`dw-t1d-001` to `dw-t1d-042`) | 42, all adults with type 1 diabetes |
| Assessment cases (`dw-dx-001` to `dw-dx-008`) | 8 (task `diagnosis_then_management`) |

A case id never changes. A case file is checked against its sha256 in `MANIFEST.json` before use.

## Where the patients come from

No patient was generated for this library, and the package holds no generator and no model that can create one. The only files
under the engine's `generator/` folder (inside `_vendor/.../assets/`) are three identity files (`POLICY.json`, `release.env` and
`RELEASE_SHA256SUMS`) that the engine verifies when it opens a case. The product cannot create patients. Every patient is a stored synthetic
record that existed before: a set of stored draws and an extended set of stored draws, plus two stored assessment patients.
The build tool reads them unchanged and wraps each in the case format.

| Source | Patients in the library |
|---|---|
| Stored draws, first set | 14 |
| Stored draws, extended set | 34 |
| Stored assessment patients | 2 |

Stored patients not used: 4 adult type 1 patients (kept in reserve) and 26 type 1 patients under 18. Management is validated for
adults only, so younger patients are excluded.

## Management cases

The 42 management cases use 42 different adults. They were chosen by a fixed rule that covers the age bands, sex, body
mass index bands and insulin delivery types in the stored set.

- 26 cases use the standard conditions (`REALISTIC`, no scenario).
- 16 cases pair a patient with a challenge condition: `challenge-a` (10 cases) or `challenge-b` (6 cases), at medium or hard difficulty
  (tags `difficulty-medium`, `difficulty-hard`, 8 cases each). These patients have no standard twin.

The doctor is not told which condition a case has, so listings show only the neutral labels `challenge-a` and `challenge-b`.
The conditions are described in [ENVIRONMENT_SPEC.md](ENVIRONMENT_SPEC.md) section 11 for people who build or analyse experiments.
Registry ids (`S02` for `challenge-a`, `S04` for `challenge-b`) exist as an advanced input to `reset(scenario=...)` for researchers.
They are not secret: the stored case file records them in its `query`, and anyone who holds the package can read it.

The summary of a case uses only what the first patient report shows: age, sex, BMI, delivery type, total daily dose and
the 14-day CGM history.

## Assessment cases

The 8 assessment cases are for the diagnosis task. The patient report before the diagnosis is the same template for every
patient, and so are their titles, summaries, tags and filters. Ids are in an order that carries no information.
The summary says that the diagnosis is not provided.

Only one assessment case continues to management; the other seven end when the diagnosis is recorded. The stored stock has
few type 1 patients with an HbA1c value. The HbA1c request must look the same for every patient, so a type 1 patient without
a value is not used in the diagnosis task. Do not use assessment cases to measure management quality.

## Filters

Filters apply to the public block: `task`, `age_band`, `sex`, `bmi_band`, `scenario`, `tag`.

| Filter | Values (cases) |
|---|---|
| `task` | `management_only` (42), `diagnosis_then_management` (8) |
| `age_band` | `18-29` (18), `30-44` (13), `45-59` (10), `60+` (9) |
| `sex` | `female` (23), `male` (27) |
| `bmi_band` | `normal` (18), `overweight` (20), `obese` (12) |
| `scenario` | `standard` (34), `challenge-a` (10), `challenge-b` (6) |
| `tag` | `type-1` (42), `aid` (37), `pump` (5), `high-glucose-history` (21), `well-controlled-history` (13), `low-glucose-history` (9), `challenge` (16), `difficulty-medium` (8), `difficulty-hard` (8), `assessment` (8), `diagnosis` (8) |

Bands. BMI: normal 18.5 to 24.9, overweight 25 to 29.9, obese 30 and above (under 18.5 is `underweight`, not present).
Age bands are in years.

Tags. `aid` is automated insulin delivery. `high-glucose-history`: at least 30% of the 14-day history above 180 mg/dL.
`low-glucose-history`: at least 4% below 70. `well-controlled-history`: at least 70% in range and under 4% below 70.
`challenge` marks a case played under a challenge condition.

## The public block

Each case file has a `public` block (what `list_patients()` shows), a `query` (the simulation conditions and the default
seed), the stored patient and neutral provenance. The stored patient and query hold simulator truth. Do not show a case
file to an agent that is being tested.

| Public key | Meaning |
|---|---|
| `id`, `title`, `summary` | Identifier and short descriptions |
| `task` | `management_only` or `diagnosis_then_management` |
| `age_band`, `sex`, `bmi_band` | From the first patient report |
| `scenario` | `standard`, `challenge-a` or `challenge-b` |
| `tags` | See above |

## Rebuilding

Maintainers rebuild the library from the stored sources with the case library build tool, and its `--check` mode confirms
that the committed files equal a rebuild. The tool needs the source repository and is not installed with the package.

## All cases

| id | task | age band | sex | BMI band | scenario | tags |
|---|---|---|---|---|---|---|
| dw-dx-001 | diagnosis_then_management | 60+ | male | obese | standard | assessment, diagnosis |
| dw-dx-002 | diagnosis_then_management | 60+ | female | obese | standard | assessment, diagnosis |
| dw-dx-003 | diagnosis_then_management | 18-29 | male | normal | standard | assessment, diagnosis |
| dw-dx-004 | diagnosis_then_management | 30-44 | male | obese | standard | assessment, diagnosis |
| dw-dx-005 | diagnosis_then_management | 30-44 | male | obese | standard | assessment, diagnosis |
| dw-dx-006 | diagnosis_then_management | 18-29 | female | overweight | standard | assessment, diagnosis |
| dw-dx-007 | diagnosis_then_management | 60+ | male | overweight | standard | assessment, diagnosis |
| dw-dx-008 | diagnosis_then_management | 60+ | female | obese | standard | assessment, diagnosis |
| dw-t1d-001 | management_only | 60+ | male | normal | standard | aid, high-glucose-history, type-1 |
| dw-t1d-002 | management_only | 18-29 | male | overweight | standard | high-glucose-history, pump, type-1 |
| dw-t1d-003 | management_only | 45-59 | female | obese | standard | aid, high-glucose-history, type-1 |
| dw-t1d-004 | management_only | 30-44 | female | normal | standard | aid, type-1, well-controlled-history |
| dw-t1d-005 | management_only | 45-59 | male | normal | standard | aid, low-glucose-history, type-1 |
| dw-t1d-006 | management_only | 30-44 | female | overweight | standard | aid, high-glucose-history, type-1 |
| dw-t1d-007 | management_only | 45-59 | female | overweight | standard | aid, high-glucose-history, type-1 |
| dw-t1d-008 | management_only | 18-29 | male | normal | standard | aid, high-glucose-history, type-1 |
| dw-t1d-009 | management_only | 18-29 | female | obese | standard | aid, high-glucose-history, type-1 |
| dw-t1d-010 | management_only | 60+ | male | obese | standard | aid, high-glucose-history, type-1 |
| dw-t1d-011 | management_only | 45-59 | male | obese | standard | aid, type-1, well-controlled-history |
| dw-t1d-012 | management_only | 18-29 | female | overweight | standard | aid, high-glucose-history, type-1 |
| dw-t1d-013 | management_only | 30-44 | female | normal | standard | aid, type-1, well-controlled-history |
| dw-t1d-014 | management_only | 30-44 | female | overweight | standard | aid, type-1, well-controlled-history |
| dw-t1d-015 | management_only | 45-59 | male | normal | standard | aid, type-1, well-controlled-history |
| dw-t1d-016 | management_only | 60+ | male | normal | standard | aid, type-1, well-controlled-history |
| dw-t1d-017 | management_only | 45-59 | male | overweight | standard | aid, high-glucose-history, type-1 |
| dw-t1d-018 | management_only | 30-44 | female | overweight | standard | aid, low-glucose-history, type-1 |
| dw-t1d-019 | management_only | 30-44 | female | overweight | standard | aid, low-glucose-history, type-1 |
| dw-t1d-020 | management_only | 45-59 | male | normal | standard | pump, type-1, well-controlled-history |
| dw-t1d-021 | management_only | 60+ | male | normal | standard | high-glucose-history, pump, type-1 |
| dw-t1d-022 | management_only | 18-29 | female | normal | standard | aid, high-glucose-history, type-1 |
| dw-t1d-023 | management_only | 30-44 | male | overweight | standard | aid, high-glucose-history, type-1 |
| dw-t1d-024 | management_only | 18-29 | female | obese | standard | aid, type-1, well-controlled-history |
| dw-t1d-025 | management_only | 18-29 | female | normal | standard | aid, type-1, well-controlled-history |
| dw-t1d-026 | management_only | 45-59 | male | overweight | standard | aid, high-glucose-history, type-1 |
| dw-t1d-027 | management_only | 30-44 | male | overweight | challenge-a | aid, challenge, difficulty-medium, low-glucose-history, type-1 |
| dw-t1d-028 | management_only | 18-29 | female | normal | challenge-b | aid, challenge, difficulty-medium, low-glucose-history, type-1 |
| dw-t1d-029 | management_only | 30-44 | male | overweight | challenge-a | aid, challenge, difficulty-hard, low-glucose-history, type-1 |
| dw-t1d-030 | management_only | 18-29 | female | overweight | challenge-a | aid, challenge, difficulty-hard, low-glucose-history, type-1 |
| dw-t1d-031 | management_only | 30-44 | male | overweight | challenge-a | aid, challenge, difficulty-medium, high-glucose-history, type-1 |
| dw-t1d-032 | management_only | 18-29 | female | normal | challenge-a | aid, challenge, difficulty-medium, low-glucose-history, type-1 |
| dw-t1d-033 | management_only | 18-29 | male | overweight | challenge-a | aid, challenge, difficulty-hard, type-1, well-controlled-history |
| dw-t1d-034 | management_only | 60+ | female | obese | challenge-b | aid, challenge, difficulty-hard, type-1, well-controlled-history |
| dw-t1d-035 | management_only | 30-44 | male | overweight | challenge-a | aid, challenge, difficulty-medium, high-glucose-history, type-1 |
| dw-t1d-036 | management_only | 18-29 | female | overweight | challenge-b | aid, challenge, difficulty-medium, high-glucose-history, type-1 |
| dw-t1d-037 | management_only | 18-29 | male | overweight | challenge-a | aid, challenge, difficulty-hard, high-glucose-history, type-1 |
| dw-t1d-038 | management_only | 18-29 | male | normal | challenge-b | aid, challenge, difficulty-hard, low-glucose-history, type-1 |
| dw-t1d-039 | management_only | 45-59 | male | normal | challenge-a | challenge, difficulty-medium, pump, type-1, well-controlled-history |
| dw-t1d-040 | management_only | 18-29 | male | normal | challenge-b | challenge, difficulty-medium, high-glucose-history, pump, type-1, well-controlled-history |
| dw-t1d-041 | management_only | 45-59 | female | obese | challenge-a | aid, challenge, difficulty-hard, high-glucose-history, type-1 |
| dw-t1d-042 | management_only | 18-29 | female | normal | challenge-b | aid, challenge, difficulty-hard, high-glucose-history, type-1 |
