# iCloud Sync for UGREEN NAS

Runs [Euphonique/iCloudSync](https://github.com/Euphonique/iCloudSync), a
package for Synology DSM, as a Docker container on UGOS Pro. This folder holds
what DSM provides on a Synology: web server, login, folder chooser, window
classes.

It is a container because UGOS packages (`.upk`) need a developer
authorization from UGREEN.

Tested on a UGREEN NAS (amd64) with real Apple accounts. arm64 is untested.

## Install

1. In UGOS, create a shared folder for the data, for example `iCloud`, and
   give your NAS user read/write permission.
2. On the NAS (SSH), look up that user's ids with `id <user name>` and the
   folder's path (usually `/volume1/iCloud`).
3. Get [docker-compose.image.yml](docker-compose.image.yml), change the lines
   marked `change` and start it:

   ```sh
   sudo mkdir -p /volume1/docker/icloudsync && cd /volume1/docker/icloudsync
   sudo curl -fsSL -o docker-compose.yml https://raw.githubusercontent.com/Netzwerkfreunde/iCloudSync/ugreen/ugreen/docker-compose.image.yml
   sudo vi docker-compose.yml
   sudo docker compose up -d
   sudo docker compose logs | grep "Setup code"
   ```

   The image is for amd64. On arm64 [build it yourself](#build-it-yourself).
4. Open `https://<NAS address>:8765`. The browser warns once, because the
   container made its certificate itself. Enter the setup code and choose a password.
5. Add your Apple account with **+**, choose the target folders, then start
   the first sync yourself. Nothing runs automatically before that.

Do not open the port to the internet. Use a VPN from outside. For a certificate
without a warning, put your own `cert.pem` and `key.pem` into `config/tls`,
delete `config/tls/self-signed` and restart. Behind a reverse proxy with HTTPS
set `ICS_TLS: "off"`; the proxy must pass on `Host` and `X-Forwarded-Proto`, and the
port must not be reachable around it.

## Show the photos in UGREEN Photos

You do not have to move anything. According to
[UGREEN](https://ai.ugreen.com/blogs/knowledge/ugreen-nas-photos), its Photos
app can add any NAS folder and leaves the files where they are:

1. In UGOS, open **Photos > Settings > Folder Scope**.
2. Add the target folder of iCloud Sync, for example `iCloud/Photos` in your
   personal folder. If photos show up twice, add only its subfolders
   `Photostream` and `Shared` (Shared Library): `Albums` holds the same photos again, as
   hard links that need no extra space. The next section needs `Albums`, though.

If you want the files inside the folder UGREEN Photos already uses, choose a new
subfolder of it as target folder in iCloud Sync, for example `Photos/iCloud`.
Do not use the folder itself, so that iCloud photos and your other photos stay
apart. If photos are already synced, the app offers to move them; choose
**Move**, otherwise everything is downloaded again.

### iCloud albums as albums in UGREEN Photos

iCloud Sync can create a conditional album in UGREEN Photos for every synced
album. It shows everything in the album's folder, so new photos turn up there
by themselves.

1. Add the folder `Albums` (and `Shared Albums`) of the target folder to the
   folder scope of UGREEN Photos, as above.
2. In `docker-compose.yml`, remove the `#` in front of the three lines below
   "Albums in UGREEN Photos", and start the project again. If UGREEN Photos is
   not installed on volume 1, change the path of the second line.
3. In iCloud Sync, turn it on in the tab **UGREEN Photos** of the account.

The albums are created after the next photo sync. Folders UGREEN Photos has not
read in by then follow after a later sync. Existing albums are never changed or
deleted, and an album you delete in UGREEN Photos is not created again.

Good to know:

- It uses a command line tool of UGREEN Photos that UGREEN does not document for
  other apps. Tested with UGREEN Photos 2.7 on an amd64 model. An update can
  break it; the sync itself does not depend on it.
- The tool needs root and can act for every NAS user. Therefore a small separate
  process in the container keeps root rights. The web interface and the sync
  cannot reach the tool, they can only ask this process to create an album for a
  folder of the account's owner. Without the three lines it does not run.

## Other Docker hosts

The image also runs on a normal Linux with Docker; the installation was tested
on Debian 13 (amd64). Follow the steps above, with these differences:

- Create the data folder yourself, for example `/srv/icloud`, and enter it as
  `source`. Leave `target` at `/volume1/iCloud`: inside the container the path
  must start with `/volume`, other folders are not offered.
- `PUID` and `PGID` are the ids of the Linux user who owns the folder, often
  both `1000`. `PUID: 0` (root) is refused.
- The file system must support hard links, for example ext4, XFS or Btrfs.
- Sign in with the app password. The sign-in with NAS users needs UGOS.

## Sign-in with NAS users

In `docker-compose.yml`, set `source` and `target` to `/volume1/@home` (the
personal folders of all NAS users) and turn on:

```yaml
      ICS_HOMES: /volume1/@home
      ICS_ADMIN_USER: <your NAS user name>
```

- Everybody signs in with the NAS user name and password, and the 2FA code if
  the account has one. UGOS checks them; the app stores neither.
- New Apple accounts sync into the user's personal folder: `iCloud/Photos` and
  `iCloud/Drive`. Users see only their own accounts and can choose only folders
  inside their own personal folder. Administrators of the NAS can also choose
  other mounted folders, but not somebody else's personal folder.
- A user needs a personal folder in UGOS, otherwise the sign-in is refused.
- The app password stays as a way in when UGOS does not answer. It signs in as
  `ICS_ADMIN_USER`. Accounts added before the switch go to that user and keep their
  target folders.
- Sessions of NAS users last 7 days. Until then, a disabled account or a
  changed password in UGOS has no effect here. A sync that is set up goes on
  even afterwards, until its Apple account is removed.
- The container can write to all personal folders, and every file belongs to
  `PUID`/`PGID`, not to the user who signed in.
- UGOS locks an account for 5 minutes after 6 wrong passwords. The app stops
  after 4.
- UGREEN does not document this login for other apps. An UGOS update can break
  it; then use the app password.

## Notes

- Only folders mounted below `/volume…` can be chosen. For another shared
  folder add a second `bind` entry to `docker-compose.yml`. Keep the photos of
  one account within one mount, hard links do not work across mounts.
- If a folder is not mounted, the sync stops with an error. Keep
  `create_host_path: false`, otherwise Docker creates an empty folder and
  two-way sync takes the files for deleted.
- `config` holds Apple sessions, settings and databases. Back it up and
  keep it private.
- Forgotten app password: delete `config/auth.json`, restart the container and
  read the new setup code from the log. Accounts and settings stay.
- Apple's trust in the app ends after a while (90 days in December 2026). A
  notification asks for a new sign-in 7 days before the end.
- Notifications go out by email or webhook. Only administrators can use a
  server in the local network.
- Every user can enter any address for Immich.
- The sync does not follow symbolic links that lead out of the target folder.
  Such files count as failed and are listed in the log.
- The import from iCloud Photo Sync only exists on Synology.

## Update

```sh
cd /volume1/docker/icloudsync
sudo docker compose pull && sudo docker compose up -d
```

## Build it yourself

UGOS has no `git`, so download the archive of a release:

```sh
mkdir iCloudSync && cd iCloudSync
curl -fsSL https://github.com/Netzwerkfreunde/iCloudSync/archive/refs/tags/v1.0.9.tar.gz | tar -xz --strip-components=1
cd ugreen
cp .env.example .env      # then edit NAS_FOLDER, PUID, PGID
sudo docker compose up -d --build
```

This uses [docker-compose.yml](docker-compose.yml). Its settings are in `.env`
and have other names there: `NAS_HOMES`, `ADMIN_USER`, `UGOS_URL`, `TLS`. To
update, unpack the new archive over the old one and run the last command again.

## Files

| File | Purpose |
|---|---|
| `docker-compose.image.yml` | installation with the ready-made image |
| `docker-compose.yml`, `Dockerfile` | build it yourself |
| `../.github/workflows/image.yml` | builds, tests and publishes the image for every release |
| `server.py` | web server, login, runs upstream's `api.cgi`, keeps the scheduler running |
| `ugos.py` | asks UGOS whether a NAS user's name, password and 2FA code are correct |
| `web/shim.js`, `web/shim.css` | the DSM classes (`SYNO.ux`, `SYNO.SDS`) upstream's `iCloudSync.js` needs, on Ext JS 3.4 |
| `web/texts.json` | replaces upstream texts that explain DSM |
| `../spk/icloudsync/src/lib/nas_platform.py` | mount check, which folders a user may use |
| `../spk/icloudsync/src/lib/path_guard.py` | keeps the sync inside the target folder |
| `../spk/icloudsync/src/lib/photo_space.py` | warns before the download when the photos will probably not fit |
| `../spk/icloudsync/src/lib/photo_check.py` | completeness check after a sync, check of the synced files on request |
| `../spk/icloudsync/src/lib/photo_outcome.py` | notification and earlier retry after a failed photo sync |
| `../spk/icloudsync/src/lib/net_guard.py` | which servers a user may send notifications to |

`iCloudSync.js` has two additions on the photo page: the file check, and warnings
shown while a sync runs. Upstream's Python files are changed in some places, and the bundled `requests`, `urllib3` and `idna` are newer and need
Python 3.10.

To merge upstream changes, run `git fetch upstream && git merge upstream/main`.
On a conflict in the top-level `README.md` keep ours
(`git checkout --ours README.md`). Then run the tests:

```sh
sudo python3.12 -m unittest discover -s ugreen/tests
```

## License

Upstream and the code of this port: MIT, see [LICENSE](../LICENSE). The image
includes [Ext JS 3.4.1](web/ext/README.md) under the GPLv3, so the interface as
a whole is distributed under the terms of the GPLv3. Other bundled software:
[licenses](../licenses/README.md).

Not affiliated with Apple, Synology or UGREEN.
