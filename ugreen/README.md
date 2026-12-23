# iCloud Sync for UGREEN NAS

Runs [Euphonique/iCloudSync](https://github.com/Euphonique/iCloudSync), a
package for Synology DSM, as a Docker container on UGREEN NAS (UGOS Pro).
Sync engine and interface are upstream's; this folder adds what DSM provides
on a Synology: web server, login, folder chooser and the window toolkit.

UGOS packages (`.upk`) need UGREEN's developer authorization, so this is a
container for the UGOS **Docker** app. It works on other Docker hosts too.

**Status:** login, interface, folder handling and HEIC conversion were tested
in the image's base system (amd64). The full image build, arm64, a real UGREEN
NAS and a sync with a real Apple account have not been tested yet.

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

4. Open `http://<NAS address>:8765`, enter the setup code and choose a password.
5. Add your Apple account with **+**, choose the target folders, then start
   the first sync yourself. Nothing runs automatically before that.

Do not put the port on the internet. The page is plain HTTP and you type your
Apple password into it: outside a trusted network use a VPN or a reverse proxy
with HTTPS (it must pass on `Host` and `X-Forwarded-Proto`).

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
  notifications.
- There is one login. Several Apple accounts are fine, separate users are not
  supported: run a second container for that.
- The import from *iCloud Photo Sync* only exists on Synology.

## Update

```sh
cd iCloudSync && git pull && cd ugreen && sudo docker compose up -d --build
```

## How it fits together

| File | Purpose |
|---|---|
| `server.py` | web server, login, runs upstream's `api.cgi`, keeps the scheduler running |
| `web/shim.js`, `web/shim.css` | the DSM classes (`SYNO.ux`, `SYNO.SDS`) upstream's `iCloudSync.js` needs, on Ext JS 3.4 |
| `web/texts.json` | replaces upstream texts that explain DSM |
| `../spk/icloudsync/src/lib/nas_platform.py` | the switch between DSM and container, and the mount check |

`iCloudSync.js` is unmodified; upstream's Python files have small hooks that do
nothing on DSM. To take over upstream changes:
`git fetch upstream && git merge upstream/main`, then run the tests:

```sh
sudo python3.12 -m unittest discover -s ugreen/tests
```

## License

Upstream and the code of this port: MIT, see [LICENSE](../LICENSE). The image
includes [Ext JS 3.4.1](web/ext/README.md) under the GPLv3, so the interface as
a whole is distributed under the terms of the GPLv3.

Not affiliated with Apple, Synology or UGREEN.
