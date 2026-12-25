# Diabetes Ward verifier: one grader for every platform, with its own data for all three tasks (hash of the answer key,
# calibration). Deterministic by default; mode ai_sme needs a stored AI SME V2 result. It never calls a model.
#   --target judge   adds the dependencies of the separate judge step, which the user runs against their own model gateway
FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS grader
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONNOUSERSITE=1 \
    OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
RUN --mount=type=bind,source=verifier/locks/requirements.lock,target=/mnt/requirements.lock \
    pip install --require-hashes --only-binary=:all: -r /mnt/requirements.lock
COPY runtime/ward_common /opt/ward/lib/ward_common
COPY verifier/dw_grader_v2 /opt/ward/lib/dw_grader_v2
COPY verifier/ward_verifier /opt/ward/lib/ward_verifier
COPY verifier/sme_v2 /opt/ward/lib/sme_v2
# the utility kernel and AI SME V2 are the frozen ones, byte for byte, or there is no image
RUN --mount=type=bind,source=verifier/grader.sha256,target=/mnt/grader.sha256 \
    cd /opt/ward/lib && sha256sum -c /mnt/grader.sha256 && chmod -R go-w,a+rX /opt/ward \
    && printf '#!/bin/sh\nexec python -B -m ward_verifier.entrypoint "$@"\n' > /usr/local/bin/ward-verify \
    && chmod 755 /usr/local/bin/ward-verify \
    && useradd -u 10001 -M -s /usr/sbin/nologin ward && install -d -o 10001 -g 10001 -m 755 /logs /logs/verifier
ENV PYTHONPATH=/opt/ward/lib WARD_VERIFIER_TASKS_DIR=/opt/ward/tasks
WORKDIR /opt/ward
# The user id of the hospital's service, so that a shared evidence volume (mode 700) can be read. Any other --user works too
# if it can read the evidence and write the output folder.
USER 10001
CMD ["ward-verify"]

FROM grader AS judge
USER root
RUN --mount=type=bind,source=verifier/locks/requirements.judge.lock,target=/mnt/requirements.lock \
    pip install --require-hashes --only-binary=:all: -r /mnt/requirements.lock
USER 10001

# Readable by every user of this container: no agent ever runs in it, and platforms choose their own user id.
FROM grader
COPY --chmod=755 inputs/diabetes-ward-001/private /opt/ward/tasks/diabetes-ward-001
COPY --chmod=755 inputs/diabetes-ward-002/private /opt/ward/tasks/diabetes-ward-002
COPY --chmod=755 inputs/diabetes-ward-005/private /opt/ward/tasks/diabetes-ward-005
ARG IMAGE_SOURCE=""
LABEL org.opencontainers.image.title="Diabetes Ward verifier" \
      org.opencontainers.image.description="The grader of Diabetes Ward, with grading data: keep it away from the agent. A local score is not independently authenticated. Synthetic patients, research use, not medical advice." \
      org.opencontainers.image.version="1.0.0rc1" \
      org.opencontainers.image.source="$IMAGE_SOURCE"
