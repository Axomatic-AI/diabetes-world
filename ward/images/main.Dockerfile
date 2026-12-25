# Diabetes Ward workstation: where the agent runs. It holds the public `ward` client and nothing else of this project:
# no simulator, no task input, no grader, no reference solver, no class counts or thresholds.
FROM python:3.11-slim@sha256:460ebf263e489b10d56154d7e3f4380623a3dbbb28c1c71d49a0a9766864801d
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONNOUSERSITE=1 WARD_URL=http://ward:8080
COPY runtime/ward_client /usr/local/lib/python3.11/site-packages/ward_client
RUN printf '#!/bin/sh\nexec python -I -m ward_client.cli "$@"\n' > /usr/local/bin/ward && chmod 755 /usr/local/bin/ward \
    && chmod -R go-w,a+rX /usr/local/lib/python3.11/site-packages/ward_client \
    && useradd -u 10002 -m -s /bin/bash doctor && mkdir -p /workspace /logs && chown 10002:10002 /workspace
WORKDIR /workspace
CMD ["sleep", "infinity"]
ARG IMAGE_SOURCE=""
LABEL org.opencontainers.image.title="Diabetes Ward workstation" \
      org.opencontainers.image.description="The agent side of Diabetes Ward: the public ward command. Synthetic patients, research use, not medical advice." \
      org.opencontainers.image.version="1.0.0rc1" \
      org.opencontainers.image.source="$IMAGE_SOURCE"
