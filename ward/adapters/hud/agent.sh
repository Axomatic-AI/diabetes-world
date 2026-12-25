#!/bin/sh
# Start sshd for the one client key the control process wrote. The private key never comes here.
set -eu
rm -f /etc/ssh/hud_host /etc/ssh/hud_host.pub
ssh-keygen -q -t ed25519 -N '' -f /etc/ssh/hud_host
cp /etc/ssh/hud_host.pub /keys/host.pub
chmod 644 /keys/host.pub
exec /usr/sbin/sshd -D -e -h /etc/ssh/hud_host \
  -o AuthorizedKeysFile=/keys/client.pub -o StrictModes=no -o AllowUsers=doctor \
  -o PasswordAuthentication=no -o KbdInteractiveAuthentication=no
