#!/bin/bash
# Dedicated verifier. It grades evidence of this task only. reward.json exists only for a valid grade.
# Deterministic grading unless WARD_GRADING_MODE says otherwise: no model call, no network.
set -uo pipefail
# Harbor restores the trial secret readable by its owner only. Hand a copy to the unprivileged grading user, then drop root.
if [ -f /var/lib/ward/secret/trial.secret ]; then
  install -o 10001 -g 10001 -m 400 /var/lib/ward/secret/trial.secret /tmp/trial.secret
  export WARD_TRIAL_SECRET_FILE=/tmp/trial.secret
fi
mkdir -p /logs/verifier && chown -R 10001:10001 /logs/verifier
exec setpriv --reuid=10001 --regid=10001 --clear-groups \
  ward-verify --task diabetes-ward-002 --trial "${WARD_HARBOR_PROJECT%%__verifier__*}__env" --evidence /var/lib/ward/evidence --out /logs/verifier
