# Diabetes Ward hospital: the generator-free Diabetes World engine, the ward service and the input of all three tasks
# (true labels, stored patients). Trusted side: never give an agent a shell in it. Start it with WARD_TASK_ID.
#   --target runtime   the same without any task; enough to run tasks/convert.py
FROM python:3.11-slim@sha256:460ebf263e489b10d56154d7e3f4380623a3dbbb28c1c71d49a0a9766864801d AS runtime
# the Diabetes World 0.1.0rc2 release candidate wheel, and no other
ARG WHEEL_SHA256=aac806d045ec519eec8f37781c158ab8428d1949d50fba55df72fb80e413d7ec
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONNOUSERSITE=1 PYTHONHASHSEED=0 \
    OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
RUN --mount=type=bind,source=images/requirements.hospital.lock,target=/mnt/requirements.lock \
    --mount=type=bind,source=wheels,target=/mnt/wheels \
    echo "$WHEEL_SHA256  $(echo /mnt/wheels/diabetesworld-*.whl)" | sha256sum -c - \
    && pip install --require-hashes --only-binary=:all: -r /mnt/requirements.lock \
    && pip install --no-index --no-deps --no-compile /mnt/wheels/diabetesworld-*.whl && pip check
COPY runtime/ward_common /usr/local/lib/python3.11/site-packages/ward_common
COPY runtime/ward_hospital /usr/local/lib/python3.11/site-packages/ward_hospital
# The ids are defaults: any user that can read the task folder and write the evidence folder will do. /var/lib/ward can be
# passed through but not listed: Harbor looks for the evidence folder as a root without capabilities.
RUN printf '#!/bin/sh\nexec python -I -m ward_hospital.service "$@"\n' > /usr/local/bin/ward-hospital \
    && chmod 755 /usr/local/bin/ward-hospital \
    && chmod -R go-w,a+rX /usr/local/lib/python3.11/site-packages/ward_common /usr/local/lib/python3.11/site-packages/ward_hospital \
    && useradd -u 10001 -M -s /usr/sbin/nologin ward \
    && install -d -o 10001 -g 10001 -m 711 /var/lib/ward \
    && install -d -o 10001 -g 10001 -m 700 /var/lib/ward/tasks /var/lib/ward/evidence /var/lib/ward/secret
ENV WARD_TASKS_DIR=/var/lib/ward/tasks WARD_EVIDENCE_DIR=/var/lib/ward/evidence
LABEL ai.axomatic.diabetesworld.wheel-sha256=$WHEEL_SHA256
USER 10001
WORKDIR /var/lib/ward
EXPOSE 8080
HEALTHCHECK --interval=5s --timeout=3s --start-period=120s --retries=24 \
  CMD python -I -c "import os,urllib.request as u; u.urlopen('http://127.0.0.1:'+os.environ.get('WARD_PORT','8080')+'/healthz',timeout=2)"
CMD ["ward-hospital", "serve"]

FROM runtime
COPY --chown=10001:10001 --chmod=700 inputs/diabetes-ward-001/instance /var/lib/ward/tasks/diabetes-ward-001
COPY --chown=10001:10001 --chmod=700 inputs/diabetes-ward-002/instance /var/lib/ward/tasks/diabetes-ward-002
COPY --chown=10001:10001 --chmod=700 inputs/diabetes-ward-005/instance /var/lib/ward/tasks/diabetes-ward-005
ARG IMAGE_SOURCE=""
LABEL org.opencontainers.image.title="Diabetes Ward hospital" \
      org.opencontainers.image.description="The simulator side of Diabetes Ward. It holds the answers: keep it away from the agent. Synthetic patients, research use, not medical advice." \
      org.opencontainers.image.version="1.0.0rc1" \
      org.opencontainers.image.source="$IMAGE_SOURCE"
