TermDock 1.0.2
==============

Start it from the application menu, or run:  termdock

Saved sessions
  "New session" saves SSH, RDP or VNC connections. Double-click to connect.
  Settings are kept in ~/.config/termdock/config.json. Passwords are never saved.

SSH and X11
  SSH uses the system OpenSSH client, so ~/.ssh/config, your keys, ssh-agent and
  known_hosts all work. For graphical programs to appear on this laptop, the
  server needs "X11Forwarding yes" and the xauth package.
  "Trusted" X11 forwarding lets the server reach your display (screen and
  keyboard). Turn it off or use "restricted" for servers you do not trust.
  The key button in the sidebar runs ssh-copy-id for password-free login.

Files (SFTP)
  The "Files" page follows the selected SSH tab and reuses its connection.
  Drag files from your file manager onto the list to upload them.

RDP and VNC
  These open in their own windows; the TermDock tab shows status and messages.
  RDP asks for the password each time. A server certificate is trusted the first
  time and refused if it later changes.

Tunnels
  A tunnel uses a saved SSH session. Password and host-key questions appear in a
  small dialog. Tunnels stop when TermDock quits.

Macros and multi-exec
  Record or write macros on the "Macros" page. Recording stops if it sees a
  password prompt, but this is a safety net only: macros are plain text.
  "Multi-exec" sends your typing to every ticked tab. Check the ticks before
  typing, and turn it off when finished.

Copy on select
  Text you select with the mouse is copied to the clipboard. Switch this off or
  on from the terminal's right-click menu. In programs that use the mouse
  themselves (such as vim or tmux in mouse mode), hold Shift while selecting.

Keys
  Ctrl+Shift+C / V      copy / paste
  Ctrl+Shift+B          hide / show the left panel (or click the arrow)
  Ctrl+Shift+T / W      new local terminal / close tab
  Ctrl+PageUp/PageDown  previous / next tab
  Ctrl + / - / 0        text size

Uninstall
  sudo apt remove termdock      (or: sudo /opt/TermDock/uninstall.sh)
