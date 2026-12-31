# Kalavara

Use cloud storage on Linux like an external drive. Free and open source.

Connect Telegram, Google Drive, OneDrive, Dropbox, Oracle Cloud or any S3 storage. Each one appears in the file manager
as a normal drive: open, edit, copy and delete files with any program. *Kalavara* (കലവറ) is Malayalam for storehouse.

![Two connected drives and one that is off](docs/home.png)

## Install

Get the file for your system from the [latest release](https://github.com/mishabvibes/kalavara/releases/latest).
Run the command in the folder where you downloaded it.

| System | File | Command |
| --- | --- | --- |
| Ubuntu 24.04+, Debian 13+, Pop!_OS 24.04, Mint 22 | `.deb` | `sudo apt install ./kalavara_0.1.0_amd64.deb` |
| Fedora | `.rpm` | `sudo dnf install ./kalavara-0.1.0-1.x86_64.rpm` |
| openSUSE Tumbleweed | `.rpm` | `sudo zypper install --allow-unsigned-rpm ./kalavara-0.1.0-1.x86_64.rpm` |
| Arch, Manjaro, EndeavourOS | `.pkg.tar.zst` | `sudo pacman -U ./kalavara-0.1.0-1-x86_64.pkg.tar.zst` |
| Other 64-bit PCs | `.AppImage` | `chmod +x Kalavara-*.AppImage`, then open it |

For ARM computers there are `arm64.deb` and `aarch64.rpm` files. They pass the same install, window and drive tests in Debian and Fedora containers on an ARM server, but have not been tried on an ARM laptop or a Raspberry Pi.
The AppImage needs systemd and `fuse3`, which most desktops already have. Keep it in one place, because the
background services start it from there. If you move it, open it once so they are updated.
To check a download, run `sha256sum -c --ignore-missing SHA256SUMS`.

Tested on Ubuntu 24.04, Debian 13, Fedora 45, openSUSE Tumbleweed and Arch in clean containers. Developed on Pop!_OS 24.04 with COSMIC.

## What it does

- **Feels local.** A copied file lands on your disk first and uploads in the background. Recently used files stay on the PC, up to a size you choose.
- **Safe eject.** Kalavara tells you when everything is uploaded, and refuses to eject while files are still going up.
- **Trash.** Files deleted in the file manager can be restored. Keep them until you empty the trash, or for 30 or 90 days.
- **Encryption, if you want it.** File contents and names are locked before they leave the PC. If you forget the passphrase, nobody can recover the files.
- **Folder backup.** Chosen folders are copied every hour. Old versions are kept, and deleting a file on the PC never deletes its backup.
- **Search** across all connected drives, an upload speed limit, and connecting at login.

![The trash page with three files that can be restored](docs/trash.png)

## Connecting Telegram

1. Sign in at [my.telegram.org](https://my.telegram.org), open *API development tools* and create an app. This gives you an API ID and hash.
2. In Kalavara choose **+**, then **Telegram**, and enter both.
3. Scan the QR code with Telegram on your phone.

Files are stored in a private channel named *Kalavara Drive* on your own account. Do not delete messages there.
The other services sign in through the browser, or ask for an access key.

## Know the limits

- **Keep another copy of anything important.** Telegram is not a storage company. It can limit or close accounts for heavy use, and its rules can change.
- Use one PC at a time for each Telegram drive.
- A file that is not on the PC yet needs the internet, and opens at the speed of your connection.
- `rm` and Shift+Delete skip the trash, as on any disk.
- If the PC loses power in the instant after saving, that last file can be lost.
- Telegram drives have been used with a real account. The other services go through rclone's own support and have not each been tested with a real account. Please [report problems](https://github.com/mishabvibes/kalavara/issues).

## Commands

```
kalavara                  open the app
kalavara list             drives and their state
kalavara connect NAME     connect a drive
kalavara eject NAME       finish uploads, then disconnect
kalavara search WORDS     find files on connected drives
kalavara trash FILE       move a file on a drive to its trash
kalavara backup           run folder backups now
```

## How it works

[rclone](https://rclone.org) mounts the storage and keeps the local cache, and systemd user services keep it running.
For Telegram, `kalavara/bridge.py` serves the private channel to rclone over WebDAV on 127.0.0.1, protected by a random token.
Files still waiting to upload when the PC stops are put back and uploaded after the next start (`kalavara/recover.py`).
Small files are packed together, large files are split at 1 GB, and copies of the index are kept in the channel, so a new PC can rebuild the drive.
Kalavara has no server of its own and collects nothing. Sign-in details stay in `~/.config/kalavara` and `~/.local/share/kalavara`, readable only by you.

## Build and test

`./install.sh` installs from source for the current user, without sudo.

```
python3 -m venv --system-site-packages .venv && .venv/bin/pip install -e .
.venv/bin/python -m unittest tests/test_store.py
KALAVARA_RCLONE=/path/to/rclone .venv/bin/python tests/e2e.py    # real mounts, a folder stands in for Telegram
packaging/build.sh       # every package, into dist/ (needs docker)
tests/packages.sh        # installs and runs each one in a clean container
```

## Licence

MIT, by [Mishab NK](https://mishabdev.vercel.app). The packages include rclone, Telethon, aiohttp and other open source parts under their own licences.
Kalavara is not affiliated with Telegram, Google, Microsoft, Dropbox, Oracle or Amazon.
