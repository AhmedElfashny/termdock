#!/bin/sh
# Run the end-to-end tests as the client user (after setup_env.sh).
here=$(dirname "$(readlink -f "$0")")
install -m 644 "$here/e2e.py" /tmp/td_e2e.py
rm -rf /tmp/td_cfg
exec su tdcli -c "cd /tmp && env DISPLAY=:99 XDG_RUNTIME_DIR=/run/tdcli XDG_CONFIG_HOME=/tmp/td_cfg TD_DUMP=${TD_DUMP:-240} \
  LANG=C.UTF-8 GDK_BACKEND=x11 SHELL=/bin/bash dbus-run-session -- ${TD_PYTHON:-/usr/bin/python3} /tmp/td_e2e.py $*"
