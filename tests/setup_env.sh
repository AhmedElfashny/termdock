#!/bin/sh
# Test servers for tests/e2e.py. For a throwaway machine only; run as root.
set -e
id tdsrv >/dev/null 2>&1 || useradd -m -s /bin/bash tdsrv
id tdcli >/dev/null 2>&1 || useradd -m -s /bin/bash tdcli
echo 'tdsrv:Secret-test-pw1' | chpasswd
mkdir -p /run/sshd /tmp/sshd
[ -f /tmp/sshd/hostkey ] || ssh-keygen -q -t ed25519 -N '' -f /tmp/sshd/hostkey
cat > /tmp/sshd/config <<CONF
Port 2222
ListenAddress 127.0.0.1
HostKey /tmp/sshd/hostkey
PidFile /tmp/sshd/pid
UsePAM yes
PasswordAuthentication yes
X11Forwarding yes
Subsystem sftp internal-sftp
CONF
pkill -f 'sshd -f /tmp/sshd/config' || true
sleep 0.5
/usr/sbin/sshd -f /tmp/sshd/config -E /tmp/sshd/log
install -d -m 700 -o tdcli -g tdcli /home/tdcli/.ssh /run/tdcli
[ -f /home/tdcli/.ssh/testkey ] || su tdcli -c "ssh-keygen -q -t ed25519 -N '' -f /home/tdcli/.ssh/testkey"
install -d -m 700 -o tdsrv -g tdsrv /home/tdsrv/.ssh
install -m 600 -o tdsrv -g tdsrv /home/tdcli/.ssh/testkey.pub /home/tdsrv/.ssh/authorized_keys
echo "[127.0.0.1]:2222 $(cut -d' ' -f1,2 /tmp/sshd/hostkey.pub)" > /home/tdcli/.ssh/known_hosts
chown tdcli: /home/tdcli/.ssh/known_hosts
x() { pgrep -f "Xvfb :$1 " >/dev/null || setsid Xvfb ":$1" -screen 0 "$2" -ac >"/tmp/xvfb$1.log" 2>&1 & }
x 99 1360x860x24
x 98 1024x768x24
sleep 2
pgrep -u tdcli openbox >/dev/null || setsid su tdcli -c 'DISPLAY=:99 openbox' >/tmp/openbox.log 2>&1 &
# RDP server sharing display :98
winpr-hash3 -u rdpuser -p Secret-test-pw1 -f sam > /tmp/rdp.sam 2>/dev/null || \
    winpr-hash -u rdpuser -p Secret-test-pw1 -f sam > /tmp/rdp.sam
pkill -f freerdp-shadow-cli || true
DISPLAY=:98 HOME=/tmp/rdphome setsid freerdp-shadow-cli3 /port:3390 /sam-file:/tmp/rdp.sam >/tmp/rdp.log 2>&1 &
# VNC server
echo vncpass1 | vncpasswd -f > /tmp/vnc.passwd
pgrep -f 'rfbport 5907' >/dev/null || setsid Xtigervnc :7 -rfbport 5907 -localhost -desktop vnc-server-under-test \
    -SecurityTypes VncAuth -PasswordFile /tmp/vnc.passwd >/tmp/vnc.log 2>&1 &
sleep 3
ss -ltn | grep -E ':(2222|3390|5907) '
