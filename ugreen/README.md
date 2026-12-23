# iCloud Sync for UGREEN NAS

Runs [Euphonique/iCloudSync](https://github.com/Euphonique/iCloudSync), a
package for Synology DSM, as a Docker container on UGREEN NAS (UGOS Pro).
Sync engine and interface are upstream's; this folder adds what DSM provides
on a Synology: web server, login, folder chooser and the window toolkit.

UGOS packages (`.upk`) need UGREEN's developer authorization, so this is a
container for the UGOS **Docker** app. It works on other Docker hosts too.

**Status:** the image is built and running on a UGREEN NAS (amd64); login page,
NAS sign-in, folder access, hard links, clean stop and a sync with a real Apple
account were checked there. arm64 has not been tested.

## Install

1. In UGOS, create a shared folder for the data, for example `iCloud`, and
   give your NAS user read/write permission.
2. On the NAS (SSH), look up that user's ids with `id <user name>` and the
   folder's path (usually `/volume1/iCloud`).
3. Get the code and enter both:

   ```sh
   git clone -b ugreen https://github.com/MicGier/iCloudSync.git
   cd iCloudSync/ugreen
   cp .env.example .env      # then edit NAS_FOLDER, PUID, PGID
   sudo docker compose up -d --build
   sudo docker compose logs | grep "Setup code"
   ```

4. Open `https://<NAS address>:8765`. The browser warns once, because the
   container made its certificate itself. Enter the setup code and choose a password.
5. Add your Apple account with **+**, choose the target folders, then start
   the first sync yourself. Nothing runs automatically before that.

Do not put the port on the internet; from outside use a VPN. For a certificate
without a warning, put your own `cert.pem` and `key.pem` into `config/tls`,
delete `config/tls/self-signed` and restart. Behind a reverse proxy with HTTPS
set `TLS=off`; the proxy must pass on `Host` and `X-Forwarded-Proto`, and the
port must not be reachable around it.

## Sign-in with NAS users

Set in `.env`:

```sh
NAS_FOLDER=/volume1/@home     # the personal folders of all NAS users
NAS_HOMES=/volume1/@home
ADMIN_USER=<your NAS user name>
```

- Everybody signs in with the NAS user name and password, and the 2FA code if
  the account has one. UGOS checks them; the app stores neither.
- New Apple accounts sync into the user's personal folder: `iCloud/Photos` and
  `iCloud/Drive`. Users see only their own accounts and can choose only folders
  inside their own personal folder. Administrators of the NAS can also choose
  other mounted folders, but not somebody else's personal folder.
- A user needs a personal folder in UGOS, otherwise the sign-in is refused.
- The app password stays as a way in when UGOS does not answer. It signs in as
  `ADMIN_USER`. Accounts added before the switch go to that user and keep their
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

## Good to know

- **One folder, one mount.** Only what is mounted below `/volume…` can be
  chosen. For another shared folder add a second `bind` entry of the same form
  to `docker-compose.yml`. Duplicates are hard links, so keep one account's
  photos within one mount.
- **Missing folder.** If the folder is not mounted, syncs stop with an error
  instead of treating it as empty. Keep `create_host_path: false`.
- **`ugreen/config`** holds Apple sessions, settings and sync databases. Back
  it up, and do not share it.
- **Forgotten password:** delete `config/auth.json`, restart the container and
  read the new setup code from the log. Accounts and settings stay.
- **Notifications** go out by email or webhook; there are no UGOS desktop
  notifications. Servers in the local network can only be used by
  administrators, everybody else needs one on the internet.
- **Immich** can be at any address, also for users who are not administrators.
- **Symbolic links** inside a target folder that lead out of it are not
  followed. Files that would go there count as failed, see the log.
- The import from *iCloud Photo Sync* only exists on Synology.

## Update

```sh
cd iCloudSync && git pull && cd ugreen && sudo docker compose up -d --build
```

## How it fits together

| File | Purpose |
|---|---|
| `server.py` | web server, login, runs upstream's `api.cgi`, keeps the scheduler running |
| `ugos.py` | asks UGOS whether a NAS user's name, password and 2FA code are correct |
| `web/shim.js`, `web/shim.css` | the DSM classes (`SYNO.ux`, `SYNO.SDS`) upstream's `iCloudSync.js` needs, on Ext JS 3.4 |
| `web/texts.json` | replaces upstream texts that explain DSM |
| `../spk/icloudsync/src/lib/nas_platform.py` | the switch between DSM and container, the mount check, and which folders a user may use |

`iCloudSync.js` is unmodified; upstream's Python files have small hooks that do
nothing on DSM. To take over upstream changes:
`git fetch upstream && git merge upstream/main` (the top-level `README.md` is
this fork's own: on a conflict keep it with `git checkout --ours README.md`),
then run the tests:

```sh
sudo python3.12 -m unittest discover -s ugreen/tests
```

## License

Upstream and the code of this port: MIT, see [LICENSE](../LICENSE). The image
includes [Ext JS 3.4.1](web/ext/README.md) under the GPLv3, so the interface as
a whole is distributed under the terms of the GPLv3.

Not affiliated with Apple, Synology or UGREEN.
