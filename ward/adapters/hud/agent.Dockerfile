# The shared agent workstation plus an ssh daemon, which is how HUD reaches an agent's shell.
# No key is baked in: the package's host keys are removed and agent.sh makes new ones at each start.
ARG MAIN_IMAGE=diabetes-ward-main:1.0.0rc1
FROM ${MAIN_IMAGE}
USER root
RUN apt-get update && apt-get install -y --no-install-recommends openssh-server && rm -rf /var/lib/apt/lists/* \
    && rm -f /etc/ssh/ssh_host_* \
    && (id doctor >/dev/null 2>&1 || useradd -u 10002 -m -s /bin/bash doctor) \
    && usermod -d /workspace doctor \
    && mkdir -p /workspace /solution /keys /run/sshd && chown doctor /workspace /solution
COPY agent.sh /usr/local/sbin/hud-agent.sh
ENTRYPOINT []
CMD ["sh", "/usr/local/sbin/hud-agent.sh"]
