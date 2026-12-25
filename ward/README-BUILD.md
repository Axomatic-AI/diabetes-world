# Building Diabetes Ward

How to get from this checkout to three images and three playable tasks. Synthetic patients, research use, not medical
advice. The interface itself is described in `ward/CONTRACT.md`.

Needs: Linux x86-64 with Docker 23 or newer (BuildKit). The network is used only while images are built (pinned base
images, hash-locked wheels). No key, no account, no company server.

## 1. The three images

The build context is a copy of three folders of `ward/`, plus the Diabetes World wheel and the task inputs:

```text
context/
  runtime/    ward/runtime/     ward_client, ward_common, ward_hospital
  verifier/   ward/verifier/    ward_verifier, dw_grader_v2, sme_v2, locks, grader.sha256
  images/     ward/images/      Dockerfiles, their .dockerignore files, requirements.hospital.lock
  wheels/     diabetesworld-0.1.0rc2-py3-none-any.whl
  inputs/     <task>/instance/ and <task>/private/ of all three tasks (section 2)
```

```bash
cd context
docker build -f images/main.Dockerfile     -t diabetes-ward-main:1.0.0rc1     .
docker build -f images/hospital.Dockerfile -t diabetes-ward-hospital:1.0.0rc1 .
docker build -f images/verifier.Dockerfile -t diabetes-ward-verifier:1.0.0rc1 .
```

| Image | Holds | Answers inside |
|---|---|---|
| `diabetes-ward-main` | the public `ward` command only | no |
| `diabetes-ward-hospital` | simulator, service, `instance/` of all three tasks (true labels, stored patients) | **yes** |
| `diabetes-ward-verifier` | grader, `private/` of all three tasks (hash of the answer key, frozen J values) | grading data, no label |

The tasks are public evaluation tasks, not held-out instances: whoever can pull the hospital image can read the answers in it. No
image holds a key or a secret. Each Dockerfile has its own `.dockerignore`, so a build never
even receives the parts it must not hold.

**Pins to record in a release manifest.** Lock files and the wheel are read from bind mounts and stay out of the layers.

| What | Value |
|---|---|
| base of main and hospital | `python:3.11-slim@sha256:460ebf263e489b10d56154d7e3f4380623a3dbbb28c1c71d49a0a9766864801d` |
| base of verifier | `python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76` |
| `diabetesworld` wheel (the 0.1.0rc2 release candidate) | `aac806d045ec519eec8f37781c158ab8428d1949d50fba55df72fb80e413d7ec` |

The hospital build stops if the wheel has another SHA-256, and writes the value to the image label
`ai.axomatic.diabetesworld.wheel-sha256`. Use the released wheel file. For another wheel give `--build-arg WHEEL_SHA256=...`
and prove equivalence again.

`--build-arg IMAGE_SOURCE=URL` fills the label `org.opencontainers.image.source` of any of the three images (default: empty,
because there is no public repository yet). Title, description and version labels are fixed. Labels change no file layer.

Optional, never needed for the default score: the image of the AI SME judge step (section 5).

## 2. The task inputs

One folder per task. They hold the answers: they go into the hospital and the verifier image only, never into Git, the workstation or
a task folder.

```text
inputs/<task>/instance/task.json              hospital   format: ward/tasks/task.schema.json
inputs/<task>/instance/patients/MANIFEST.json
inputs/<task>/instance/patients/<ID>.json     20 files   format: diabetesworld.case.1
inputs/<task>/private/expected.json           verifier   identity of the task, hash of its answer key
inputs/<task>/private/calibration.json        verifier   the frozen J values of the task
```

`<task>` is the stored instance name, which `WARD_TASK_ID` and `ward-verify --task` also take:

| Public task | Stored instance |
|---|---|
| `diabetes-ward-001` | `diabetes-ward-001` |
| `diabetes-ward-002` | `diabetes-ward-002` |
| `diabetes-ward-003` | `diabetes-ward-005` |

The public tasks are numbered in order; the images keep the name the third instance was built with, so its evidence and the
verifier's `details.json` show that name. The Harbor, HUD and Prime Intellect packages translate it (`ward/tasks/tasks.json`).

**From a public copy:** take them out of the released images with `docker create` and `docker cp`. In the hospital image
`/var/lib/ward/tasks/<task>` is `instance/`; in the verifier image `/opt/ward/tasks/<task>` is `private/`.

**Private source:** they were made once from the frozen Stage 1 pack by `ward/tasks/convert.py`, with the engine whose fingerprint they
name. The pack, `convert.py` and `replay.py` (section 4) are not part of a public copy.

```bash
docker build -f images/hospital.Dockerfile --target runtime -t ward-hospital-runtime .        # needs no inputs
docker run --rm --network none --user "$(id -u):$(id -g)" \
  -v PACK:/pack:ro -v CHECKOUT/ward/tasks/convert.py:/convert.py:ro -v "$PWD/inputs:/out" \
  ward-hospital-runtime python -B /convert.py /pack /out
```

A changed engine or a changed `ward_hospital/engine_ext` gives another engine fingerprint. The hospital then refuses the
old inputs, and they must be converted and proven equivalent again. Other code changes do not matter to the inputs.
Hospital and verifier must be built from the same `inputs/`. A conversion is repeatable: the same pack and the same engine give the
same bytes. The inputs hold no secret; the key that seals evidence is made for each trial (section 3).
The fingerprint is over exact bytes, comments and line endings included.

## 3. One task

The task is chosen when the containers start. The variable is **`WARD_TASK_ID`**, for both the hospital and the verifier.

From the root of the checkout, in an empty state (no folder `evidence`, `secret` or `out`):

```bash
NAME=${NAME:-ward}
docker network create --internal $NAME-net

# hospital: no default task; a missing or unknown name ends the program with a message.
# It makes the secret of this trial
docker run -d --name $NAME-hospital --network $NAME-net --network-alias ward --cap-drop ALL \
  --security-opt no-new-privileges -e WARD_TASK_ID=diabetes-ward-001 diabetes-ward-hospital:1.0.0rc1
until [ "$(docker inspect -f '{{.State.Health.Status}}' $NAME-hospital)" = healthy ]; do sleep 1; done

# workstation: the agent runs as the user `doctor`; it reaches http://ward:8080 and nothing else
docker run -d --name $NAME-main --network $NAME-net -u doctor diabetes-ward-main:1.0.0rc1

# a simple example in place of an agent: one label for everybody, 28 rounds without a change, a handover
docker exec -i $NAME-main python3 - <<'EOF'
import json, subprocess
def ward(*args, text=None):
    return json.loads(subprocess.run(["ward", *args], input=text, capture_output=True, text=True, check=True).stdout)
records = ward("intake")["data"]["records"]
ward("classify", "-", text=json.dumps({r["id"]: "no_diabetes" for r in records}))
for _ in range(28):
    ward("ward")                 # read the sheet of the round
    ward("inspect")              # open no chart: a round without a change
ward("handover", "-", text="Example. No chart was opened and no setting was changed.")
EOF

# after the agent stopped: close the episode, copy evidence and trial secret out, grade without a network
docker exec $NAME-hospital ward-hospital finalize --cause closed_early
docker cp $NAME-hospital:/var/lib/ward/evidence evidence
docker cp $NAME-hospital:/var/lib/ward/secret secret
mkdir out
docker run --rm --network none --user "$(id -u):$(id -g)" -v "$PWD/evidence:/evidence:ro" \
  -v "$PWD/secret:/var/lib/ward/secret:ro" -v "$PWD/out:/logs/verifier" \
  diabetes-ward-verifier:1.0.0rc1 ward-verify --task diabetes-ward-001 --evidence /evidence --out /logs/verifier
cat out/score.json

docker rm -f $NAME-main $NAME-hospital
docker network rm $NAME-net
```

The score is 5.7142857143 of 100, `score_kind` `deterministic`; the reward is 0.057142857143 (D = 0.2, M = 0). Keep `evidence`,
`secret` and `out/details.json` away from an agent: true labels, the key of the seal, evaluator values.

**The trial secret** is the key of the seal. It is new for every trial and in no image. Here the hospital made it. To supply your own,
give the same `-e WARD_TRIAL_SECRET=...` (at least 32 characters, for example from `openssl rand -hex 32`) to the hospital and to the
verifier, or a mounted file and `-e WARD_TRIAL_SECRET_FILE=...`; never to the workstation. Without the secret the verifier gives no
grade (`no_trial_secret`). The secret does not authenticate a score: whoever runs the trial has it. `score.json` says so in its
field `authentication`. More: `ward/CONTRACT.md`, sections 7 and 8.

`ward-verify --task NAME` (or `WARD_TASK_ID`) refuses evidence of any other task: status `UNGRADED`, reason
`identity_mismatch: task`, no reward. Evidence that names a task this verifier does not hold: `unknown_task`. Always give the
task in a test entry; without it the evidence itself says which task it is. `--trial ID` (or `WARD_TRIAL_ID`) pins the trial
too; optional.

Without `--user` the verifier runs as user 10001, the id of the hospital's service. It can then read a shared evidence volume,
but not a copy that `docker cp` made for you, and it cannot write a folder of yours. Hence `--user` above. An image built on top
that runs commands needs `USER root` first and `USER 10001` at the end.

| Folder in the hospital | Mode | Why |
|---|---|---|
| `/var/lib/ward` | 711 | Harbor looks for the evidence folder as a root without capabilities |
| `/var/lib/ward/tasks`, `/var/lib/ward/evidence`, `/var/lib/ward/secret` | 700, user 10001 | only the service reads them |

A platform task folder therefore needs only: `ward/tasks/instruction.md` (same for all tasks), the public facts of
`ward/tasks/tasks.json`, the three image names, a way to hand evidence and trial secret from the hospital to the verifier, and a
test entry that calls `ward-verify --task`.

Other places and no Docker (Python 3.11 or newer for the verifier part, 3.11 for the hospital):

```bash
pip install numpy==2.3.5 scipy==1.16.3 diabetesworld-0.1.0rc2-py3-none-any.whl ./ward/runtime
export WARD_TRIAL_SECRET=...            # new for every trial; for these two programs only
WARD_TASK_DIR=INPUTS/diabetes-ward-001/instance WARD_EVIDENCE_DIR=... ward-hospital serve
PYTHONPATH=ward/runtime:ward/verifier python -m ward_verifier.entrypoint \
  --evidence ... --private INPUTS/diabetes-ward-001/private --out ...
```

Then keep the agent away from both folders and the secret yourself: other user, other file system, network only.

## 4. Check a build

```bash
docker run --rm --network none -v "$PWD/verifier/tests:/t:ro" diabetes-ward-verifier:1.0.0rc1 python -B /t/test_verifier.py
docker run --rm --network none -v "$PWD/verifier/tests:/t:ro" ward-judge python -B /t/test_judge_step.py      # section 5
docker run --rm --network none -v "$PWD/runtime/tests:/t:ro" diabetes-ward-hospital:1.0.0rc1 python -B /t/test_hospital.py
python3 CHECKOUT/ward/tasks/replay.py --controls PACK/controls --out OUT --runs 2      # needs the frozen pack
```

`replay.py` plays the scripted controls of each task on the built images and compares every value with the stored records.
The results of this release are in `ward/qa/EQUIVALENCE.md`. The frozen pack and the scripted
controls are private. Without them, run the example of section 3 once per task: M must be exactly 0.

## 5. AI SME (optional, off by default)

**Live judge integration is UNVERIFIED in this release.** The code is AI SME V2, rubric `dward.sme.2`. It was tested with
recorded results of the closed V2 evaluation and with a stand-in model on 127.0.0.1, never with a live model.

What you must bring: **a model gateway of your own on 127.0.0.1**, which speaks the Anthropic Messages protocol, holds your key and
serves `claude-fable-5-2`. The frozen worker reaches a model only through `http://127.0.0.1:PORT` and sends the placeholder key
`bridge-no-key`. It takes no key, no other address and no other model. No Axomatic key exists in this release and none is
needed. The calls are paid by you: up to 12 calls for a ward of 20 people, more if an answer is refused.

```bash
docker build -f images/verifier.Dockerfile --target judge -t ward-judge .      # rewardkit 0.2.4; no task data in this image
```

Run the first command in the build context (section 1), the others in the folder that holds `evidence`, `secret` and `out` of section 3.

```bash
RUN="docker run --rm --user $(id -u):$(id -g) -v $PWD/evidence:/evidence:ro \
  -v $PWD/secret:/var/lib/ward/secret:ro -v $PWD/out:/logs/verifier"

# 1. the blinded input of the judge; status JUDGE_PENDING, no score
$RUN --network none diabetes-ward-verifier:1.0.0rc1 ward-verify --task diabetes-ward-001 --evidence /evidence \
  --mode ai_sme --sme-packet-only
# 2. the judge, in the network of your gateway (here: a gateway on the host)
$RUN --network host ward-judge python -m sme_v2.run judge --out /logs/verifier/sme --base-url http://127.0.0.1:PORT
$RUN --network none ward-judge python -m sme_v2.run score --out /logs/verifier/sme
# 3. the score with AI SME; status AI_SME_GRADED
$RUN --network none diabetes-ward-verifier:1.0.0rc1 ward-verify --task diabetes-ward-001 --evidence /evidence \
  --mode ai_sme --sme-result /logs/verifier/sme/record
```

A judge call without a valid answer has no vote. The result is then not valid and there is no score. Run step 2 again: valid votes
are kept and not asked again.

The files of `verifier/sme_v2/` are the frozen ones, byte for byte. The build stops if one differs (`verifier/grader.sha256`). Only
`__init__.py` is new. `run.py` is not part of the rubric hash; the other seven are listed in the freeze manifest of V2.

| File | SHA-256 |
|---|---|
| `ledger.py` | `817772d0710b5dc8cfb1b27ee28d4ee2af4de9c9c7c5da610d1dfefb88052954` |
| `rubric.py` | `556aeae968ae10f6f328a8d90ea323e96d58c3b6b9681d09a3dc5d8e1d7427a5` |
| `casefile.py` | `544d73efd25cbd39440acd7866ab78e452e3aa852ddb4dd4c265ed4819699af4` |
| `validate.py` | `4b23b729356564dfc4264a9d241f5300057366465fffbe8883db458625822778` |
| `score.py` | `1f5091c8c7da884736664d112910b21904f0fc188a729a6b87e6787a264ad66a` |
| `worker.py` | `d9d45f112f574278a666ef24b3a79ba40d3e58e5d64f6ee96323d93a0201c519` |
| `run.py` | `201c7e293fc903a83d7ce1c77e8fcbe8103320ab4e7406dd8ac08ce2eae486ce` |
| `judge/prompt.md` | `4a3188929a7ddcd04c82de28335f68ae28f5207b7690559ba6ecbd96b96c29cb` |
