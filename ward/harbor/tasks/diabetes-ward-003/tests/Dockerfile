FROM ghcr.io/axomatic-ai/diabetes-ward-verifier:1.0.0rc1
USER root
COPY test.sh /tests/test.sh
RUN sed -i 's/\r$//' /tests/test.sh && chmod 755 /tests/test.sh
