#!/bin/sh
# Remove TermDock. Your saved sessions in ~/.config/termdock are kept.
set -e
if [ "$(id -u)" -ne 0 ]; then
    echo "Run this with sudo: sudo /opt/TermDock/uninstall.sh" >&2
    exit 1
fi
apt-get remove termdock
echo "Saved sessions are still in ~/.config/termdock; delete that folder to erase them."
