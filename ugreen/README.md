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

UGREEN Photos can show any folder of the NAS and leaves the files where they
are. You do not have to move anything.

### Step 1: add the folders

In UGOS, open **Photos > Settings > Folder Scope** (German: **Fotos >
Einstellungen > Ordnerbereich**) and add folders of the target folder of iCloud
Sync, for example of `iCloud/Photos` in your personal folder:

| Folder | Contains | Add it |
|---|---|---|
| `Photostream` | your library | always |
| `Shared` | the Shared Library | if you sync it |
| `Albums` | the photos of your albums again, as hard links without extra space | only for albums, see step 2 |
| `Shared Albums` | shared albums | if you sync them |

With `Albums`, photos may show up twice in the timeline of UGREEN Photos,
because the same photo is then in two folders. If that bothers you, leave
`Albums` out and do without the albums.

UGREEN Photos then reads the folders in. With many photos this takes a while.

If you want the files inside the folder UGREEN Photos already uses, choose a new
subfolder of it as target folder in iCloud Sync, for example `Photos/iCloud`.
Do not use the folder itself, so that iCloud photos and your other photos stay
apart. If photos are already synced, the app offers to move them; choose
**Move**, otherwise everything is downloaded again.

### Step 2: iCloud albums as albums in UGREEN Photos (optional)

iCloud Sync 1.0.10 and newer can create a conditional album in UGREEN Photos for
every synced album. It shows everything in the album's folder, so new photos
turn up there by themselves.

1. Add `Albums` (and `Shared Albums`) to the folder scope, as in step 1.
2. Check on the NAS (SSH) where UGREEN Photos is installed:

   ```sh
   ls -d /volume*/@appstore/com.ugreen.photo/cli
   ```

3. In `docker-compose.yml`, remove the `#` in front of the three lines below
   "Albums in UGREEN Photos". If your file is older and does not have them, add
   them at the end of `volumes:`, indented like the other entries there:

   ```yaml
         - {type: bind, source: /run/ugreen/grpc, target: /run/ugreen/grpc, read_only: true, bind: {create_host_path: false}}
         - {type: bind, source: /volume1/@appstore/com.ugreen.photo/cli, target: /ugos/photos, read_only: true, bind: {create_host_path: false}}
         - {type: bind, source: /usr/lib, target: /ugos/lib, read_only: true, bind: {create_host_path: false}}
   ```

   If the command in item 2 showed another volume, change `/volume1` in the second line.
4. Start the project again and check the connection:

   ```sh
   sudo docker compose up -d
   sudo docker compose logs | grep "Ready to create albums"
   ```

5. In iCloud Sync, open the photos of the account, tab **UGREEN Photos**, tick
   **Create albums in UGREEN Photos** and save. Every account has its own switch.
6. Start a photo sync or wait for the next one. The albums are created at its
   end, and the tab shows the result.

   ![The tab UGREEN Photos with the switch and the result of the last run (sample data)](../docs/screenshot-ugreen-photos.png)

   In UGREEN Photos they are under **Personal Albums**:

   ![Six albums in UGREEN Photos, created by iCloud Sync (sample data)](../docs/screenshot-ugreen-albums.png)

#### Albums by person for the Shared Library (optional)

If two or more people of a Shared Library use the same iCloud Sync, the tab
**UGREEN Photos** also offers **Also albums by person for the Shared Library**.
For Anna, for example, the other accounts then get two albums:

| Album | Shows |
|---|---|
| `New from anna` | what Anna added to the Shared Library in the last 30 days |
| `From anna` | everything Anna added |

- `Albums` must be in the folder scope and "All Photos" of the Shared Library
  must be selected for the sync.
- The name is the NAS user of the other account. That account must have been
  synced once since the update. People without an account here are left out.
- Apple notes who added a photo, not who took it.
- The photos are hard links in `Albums/From anna` and need no extra space. With
  `Shared` in the folder scope as well, they show up twice in the timeline.
- With the Immich upload, the tab **Immich** offers the same as tags, for
  example `Shared/From anna`. The API key then also needs `tag.create` and
  `tag.asset`. Every photo is tagged once; a tag you remove stays away.
- Turning it off removes the links at the next sync. The albums stay, empty.

What the tab may say:

| Message | Meaning |
|---|---|
| The connection to UGREEN Photos is missing | The three lines are not active or a path is wrong, see items 2 to 4 |
| UGREEN Photos does not know these folders yet | The folder is missing in the folder scope or not read in yet. The next sync tries again |
| Skipped, because an album with this name exists already | Rename or delete that album in UGREEN Photos; the next sync tries again |

Good to know:

- Existing albums are never changed or deleted. An album you delete in UGREEN
  Photos is not created again, unless you turn the switch off, save, and turn it
  on again.
- The albums belong to the owner of the personal folder. For a target folder in
  a shared folder they belong to the NAS user of `PUID`, or with the
  [sign-in with NAS users](#sign-in-with-nas-users) to the user who owns the
  account in iCloud Sync. Shared folders are untested.
- It uses a command line tool of UGREEN Photos that UGREEN does not document for
  other apps. Tested with UGREEN Photos 2.7 on an amd64 model. An update can
  break it; the sync itself does not depend on it.
- The tool needs root and can act for every NAS user. Therefore a small separate
  process in the container keeps root rights. The web interface and the sync
  cannot reach the tool, they can only ask this process to create an album for a
  folder of the account's owner. Without the three lines it does not run.

Without the three lines you can create such an album by hand: in UGREEN Photos,
create a conditional album and choose the album's folder as its source (taken
from UGREEN's manual, not tested).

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

## Save space (optional)

On Btrfs and XFS, files with the same content can use the same space on the
drive. Tick **After every sync, let identical files share their space** in the tab
**Target folder** of the photos. Every account has its own switch, it is off at first.

At the end of a photo sync, the app then looks for copies of this account's photos

- in the folders of all accounts in this app, for example of a Shared Library,
- in Immich, if the photos are uploaded with **Immich** and a local copy is kept.

Nothing is deleted or replaced. The kernel compares the files byte for byte and
shares only what is equal. Both stay files of their own with their own name, date
and rights. It needs neither root rights nor `privileged`.

For Immich, the administrator also activates the line with `/immich` in
`docker-compose.yml`. Its source is the folder that is `UPLOAD_LOCATION` in Immich's
`.env`. It must be on the same volume as the photos, and `PUID` must be able to
read the files in it. The app only reads there.

- The first run reads all files in question. It stops after 30 minutes and goes on
  at the next sync. Later runs only look at new files.
- Until this is done, the sync counts as running.
- Snapshots keep the old space in use until they are deleted.
- File managers still show the full size of every file. The free space of the
  volume shows the difference; the log has a line `Save space:`.

## Free iCloud storage (optional)

The tab **Free iCloud storage** moves photos that are saved on the NAS to
"Recently Deleted" in iCloud. Nothing is deleted unless you start it or turn on
the automatic run.

**They disappear from all devices of the account.** Apple deletes them for good
after about 30 days, only then is the storage free. After that the NAS may hold
the only copy: have a backup outside this NAS first. Copies that
[share their space](#save-space-optional) are no backup of each other.

1. Choose which photos stay: those of the last 30 days to 3 years or from a date
   on, favorites, chosen albums.
2. **Scan** shows how many photos can be deleted and why the others stay.
3. Optionally choose groups, the biggest first: photos, videos, and RAW files and
   RAW+JPEG pairs by camera maker. This needs no new scan.
4. **Delete in iCloud** deletes exactly these after a confirmation.

![The tab Free iCloud storage after a scan (sample data)](../docs/screenshot-free-icloud.png)

**Delete automatically after every sync** does the same at the end of every photo
sync, for at most 30 minutes. It can be turned on after a scan and turns itself
off when a scan with other settings is started.

A photo is always deleted as a whole: Apple offers no way to delete only the RAW
file and keep the JPEG or the edited version in iCloud. If you do not select all
groups, the automatic run leaves everything else alone, also files of a camera you
buy later.

The iPhone camera notes settings next to some photos: crop to 16:9, filter,
portrait effect, about 1 KB without picture data. They are gone with the photo
unless you turn on **Also save the settings of the iPhone camera** in the photo
settings first. The sync then puts them next to the photo as `<name>.AAE`, also
for photos saved earlier, and a photo is only deleted if this file is there and
unchanged. Without it the original on the NAS is complete, but may look different
than in Apple Photos, for example uncropped. With the Immich upload, the option
**Show photos as the iPhone camera cropped them** in the tab **Immich** crops
them there, at most 500 per sync and each only once. It can be undone in Immich
and needs a version with an editor (tested with 4.0). Live Photos, filters and the
portrait effect are not possible. Whether Apple Photos uses the file
when you import the photo again is not tested.

A photo stays in iCloud if

- it was taken or added after the limit, or has no date
- the original, the video of a Live Photo, the second file of a RAW+JPEG pair or
  the edited version is not on the NAS. The files are read completely and
  compared with Apple's checksum before every deletion
- Apple has something the sync does not save: bursts, the edited video of a Live
  Photo
- it belongs to the Shared Library, which is never touched
- it was deleted here before and you restored it: it is never deleted again

With "Overwrite" for files with the same name, nothing is deleted. The file
`config/accounts/<id>/free_icloud_deleted.jsonl` lists every photo
Apple was asked to delete, and the outcome.

## Notes

- Only folders mounted below `/volume…` can be chosen. For another shared
  folder add a second `bind` entry to `docker-compose.yml`. Keep the photos of
  one account within one mount, hard links do not work across mounts.
- If a folder is not mounted, the sync stops with an error. Keep
  `create_host_path: false`, otherwise Docker creates an empty folder and
  two-way sync takes the files for deleted.
- `config` holds Apple sessions, settings and databases. Back it up and
  keep it private.
- With "JPG" or "both" as the file format, every sync also makes the JPG files
  missing next to HEIC files saved earlier, up to 30 minutes per sync. This
  includes photos saved before you chose the format, and JPG files you deleted.
  These HEIC files are kept, also with "JPG only". It does not apply with the
  upload to Immich, which gets the originals.
- "Thorough check" on the overview page of an account reads all its photo files
  and compares them with Apple's checksum. It only reports and can be stopped. It
  can take hours. Files that were converted to JPG are only checked by size or
  presence, files edited on the NAS are reported as different.
- Forgotten app password: delete `config/auth.json`, restart the container and
  read the new setup code from the log. Accounts and settings stay.
- Apple's trust in the app ends after a while (90 days in December 2026). A
  notification asks for a new sign-in 7 days before the end.
- Different photos with the same name are all saved: the later one gets a suffix.
  The setting for name conflicts is only about files the sync did not create. If
  such a file is the same photo, the sync takes it over instead of downloading it,
  for example after the sync database was reset.
- On Btrfs, a photo that is already on the NAS, also from another account in this
  app, is saved as a clone (reflink): no download, no additional space, but a
  file of its own. Where that is not possible, it is downloaded as usual. Files
  saved twice before can [share their space](#save-space-optional).
- Notifications go out by email or webhook. Only administrators can use a
  server in the local network.
- With email or webhook on, you are also told when no photo sync has succeeded for
  48 hours or no iCloud Drive sync for 24 hours. The hours can be changed in the
  notification settings, 0 turns it off. It needs a running container.
- Every user can enter any address for Immich.
- The sync does not follow symbolic links that lead out of the target folder.
  Such files count as failed and are listed in the log.
- The import from iCloud Photo Sync only exists on Synology.

## Update

```sh
cd /volume1/docker/icloudsync
sudo docker compose pull && sudo docker compose up -d
```

Your `docker-compose.yml` stays as it is. New optional settings, such as the lines
for [albums in UGREEN Photos](#step-2-icloud-albums-as-albums-in-ugreen-photos-optional),
have to be added by hand.

## Build it yourself

UGOS has no `git`, so download the archive of a release:

```sh
mkdir iCloudSync && cd iCloudSync
curl -fsSL https://github.com/Netzwerkfreunde/iCloudSync/archive/refs/tags/v1.0.15.tar.gz | tar -xz --strip-components=1
cd ugreen
cp .env.example .env      # then edit NAS_FOLDER, PUID, PGID
sudo docker compose up -d --build
```

This uses [docker-compose.yml](docker-compose.yml). Its settings are in `.env`
and have other names there: `NAS_HOMES`, `ADMIN_USER`, `UGOS_URL`, `TLS`. To
update, unpack the new archive over the old one and run the last command again.
This replaces `docker-compose.yml`: activate the lines for albums in UGREEN
Photos again if you use them.

## Files

| File | Purpose |
|---|---|
| `docker-compose.image.yml` | installation with the ready-made image |
| `docker-compose.yml`, `Dockerfile` | build it yourself |
| `../.github/workflows/image.yml` | builds, tests and publishes the image for every release |
| `server.py` | web server, login, runs upstream's `api.cgi`, keeps the scheduler running |
| `photos_albums.py` | creates the albums in UGREEN Photos, the only part that stays root |
| `ugos.py` | asks UGOS whether a NAS user's name, password and 2FA code are correct |
| `web/shim.js`, `web/shim.css` | the DSM classes (`SYNO.ux`, `SYNO.SDS`) upstream's `iCloudSync.js` needs, on Ext JS 3.4 |
| `web/texts.json` | replaces upstream texts that explain DSM |
| `../spk/icloudsync/src/lib/nas_platform.py` | mount check, which folders a user may use |
| `../spk/icloudsync/src/lib/path_guard.py` | keeps the sync inside the target folder |
| `../spk/icloudsync/src/lib/photo_space.py` | warns before the download when the photos will probably not fit |
| `../spk/icloudsync/src/lib/photo_check.py` | completeness check after a sync, check of the synced files on request |
| `../spk/icloudsync/src/lib/photo_outcome.py` | notification and earlier retry after a failed photo sync |
| `../spk/icloudsync/src/lib/overdue.py` | notification when no sync has succeeded for too long |
| `../spk/icloudsync/src/lib/photos_app.py` | decides after a sync which albums UGREEN Photos should get |
| `../spk/icloudsync/src/lib/heic_catchup.py` | makes JPG files that are missing next to HEIC files after a sync |
| `../spk/icloudsync/src/lib/space_saver.py` | lets identical files share their space after a sync |
| `../spk/icloudsync/src/lib/file_hash.py` | compares files with Apple's checksum |
| `../spk/icloudsync/src/lib/net_guard.py` | which servers a user may send notifications to |

`iCloudSync.js` has three additions on the photo page: the file check, warnings
shown while a sync runs, and the tab for UGREEN Photos. Upstream's Python files are changed in some places, and the bundled `requests`, `urllib3` and `idna` are newer and need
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
