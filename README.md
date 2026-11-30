# TermDock

A remote session manager for **Linux**, built for **Debian 13** and Debian-based
systems. SSH, SFTP, X11 forwarding, RDP, VNC and SSH tunnels in one window.

![TermDock with saved sessions and an SSH tab](docs/screenshots/ssh-session.png)

## Features

- Saved connections in a side panel, grouped in folders, with search
- Tabbed SSH sessions with X11 forwarding, plus local terminal tabs
- SFTP file panel that reuses the SSH tab's login: browse, upload, download,
  rename, delete
- RDP (FreeRDP) and VNC (TigerVNC) sessions, each in its own window
- Saved SSH tunnels: local, remote and dynamic (SOCKS)
- Macros (write or record) and multi-exec, which types into several tabs at once
- Copy on select, and a side panel you can hide (`Ctrl+Shift+B`)

## Screenshots

All screenshots use made-up demo data on a test system.

### SFTP file panel

![File panel browsing the server of the open SSH tab](docs/screenshots/sftp-files.png)

### Multi-exec

![Typing the same commands into three servers at once](docs/screenshots/multi-exec.png)

### SSH tunnels

![Saved tunnels, two active and one stopped](docs/screenshots/tunnels.png)

### Macros

![List of saved macros](docs/screenshots/macros.png)

### New session

![Dialog for saving a new SSH connection](docs/screenshots/new-session.png)

### Side panel hidden

![Terminal using the full window width](docs/screenshots/panel-hidden.png)

## Requirements

- Debian 13, or a Debian-based distribution with `apt` and Python 3.11 or newer
- `apt` installs the rest: GTK 3, VTE, Paramiko, OpenSSH client, xauth,
  FreeRDP 3 and the TigerVNC viewer

Automated tests run on Ubuntu 24.04. The app has also been installed and used
for an SSH session on Debian 13. Other distributions are untested.

## Install

```bash
git clone https://github.com/AhmedElfashny/termdock.git termdock
cd termdock
./packaging/build.sh
sudo apt update
sudo apt install ./dist/termdock_*_all.deb
```

The application is installed in `/opt/TermDock`, with a menu entry, an icon and
the `termdock` command linked under `/usr`.

## Uninstall

```bash
sudo apt remove termdock
```

Saved sessions stay in `~/.config/termdock`.

## Security notes

- There is no field for saving passwords. Use SSH keys (the key button runs
  `ssh-copy-id`).
- Macros are stored as plain text. Recording stops when it recognises an English
  password prompt, but do not rely on that alone.
- X11 forwarding is "trusted" by default, which lets a server reach your screen
  and keyboard. Turn it off for servers you do not trust.
- RDP certificates are trusted on first connection and refused if they change.

## Usage notes

See [src/README.txt](src/README.txt).

## Tests

`tests/` holds end-to-end tests against local SSH, RDP and VNC servers.

> **Warning:** run them only in a disposable virtual machine or container.
> `tests/setup_env.sh` must run as root, creates user accounts with a known test
> password and starts servers.

After building and installing the package, with the server and X tools named in
the setup script installed:

```bash
sudo ./tests/setup_env.sh
sudo ./tests/run.sh
```

## Disclaimer

TermDock is an independent project. It is not affiliated with or endorsed by
Mobatek, the maker of MobaXterm.
