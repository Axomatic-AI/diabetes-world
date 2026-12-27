# HUD control process only. No agent shell, no hidden truth, no grader, no solver.
ARG CONTROL_IMAGE=python@sha256:460ebf263e489b10d56154d7e3f4380623a3dbbb28c1c71d49a0a9766864801d
FROM ${CONTROL_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HUD_TELEMETRY_ENABLED=0 HUD_CLI_ANALYTICS_ENABLED=0 HUD_TRACE_DIR=
RUN pip install --no-cache-dir hud==0.6.27
COPY env.py relay.py instruction.md /opt/hud/
