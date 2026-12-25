# Diabetes World Environment. Build context is this distribution tree (the folder holding pyproject.toml):
#   docker build -f docker/Dockerfile -t diabetesworld:0.1.0rc3 .
# The network is needed only to build (base image and hash-locked wheels). Needs BuildKit (the Docker default).
FROM python:3.11-slim@sha256:460ebf263e489b10d56154d7e3f4380623a3dbbb28c1c71d49a0a9766864801d AS build
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1
COPY docker/build-requirements.lock /tmp/build-requirements.lock
RUN pip install --require-hashes --only-binary=:all: -r /tmp/build-requirements.lock
COPY . /src
RUN python -m build --wheel --no-isolation --outdir /wheels /src

FROM python:3.11-slim@sha256:460ebf263e489b10d56154d7e3f4380623a3dbbb28c1c71d49a0a9766864801d
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 \
    DIABETESWORLD_DATA_DIR=/data
COPY docker/requirements.lock /tmp/requirements.lock
RUN pip install --require-hashes --only-binary=:all: -r /tmp/requirements.lock && rm /tmp/requirements.lock
# --no-index: the `playground` extra must be fully covered by the lock above, or the build fails here.
# --find-links by name, not the file path: pip then records no build path. --no-compile: the image holds no bytecode of this package.
RUN --mount=type=bind,from=build,source=/wheels,target=/wheels \
    pip install --no-compile --no-index --pre --find-links /wheels "diabetesworld[playground]" && pip check
# /data is writable by any user id (sticky, like /tmp), so a platform that assigns its own numeric user can save cases
# too. The image's own user is a default, not a requirement.
RUN useradd -u 10001 -M -s /usr/sbin/nologin dw && install -d -m 1777 -o 10001 -g 10001 /data
USER 10001
WORKDIR /data
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=5s --start-period=30s --start-interval=1s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/ready', timeout=4)"]
ARG IMAGE_SOURCE=https://github.com/Axomatic-AI/diabetes-world
LABEL org.opencontainers.image.title="Diabetes World Environment" \
      org.opencontainers.image.description="Simulation environment over stored synthetic patients. Research use, not medical advice." \
      org.opencontainers.image.version="0.1.0rc3" \
      org.opencontainers.image.vendor="Axomatic AI" \
      org.opencontainers.image.source="$IMAGE_SOURCE"
CMD ["diabetesworld", "playground", "--host", "0.0.0.0", "--port", "8000", "--data-dir", "/data"]
