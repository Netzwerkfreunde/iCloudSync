# iCloud Sync for UGREEN NAS

Downloads iCloud Photos and iCloud Drive to a UGREEN NAS (UGOS Pro). iCloud
Drive can also sync both ways. Runs as a Docker container, also on other
Docker hosts.

Fork of [Euphonique/iCloudSync](https://github.com/Euphonique/iCloudSync) by
Pascal Pagel, a package for Synology DSM. The sync engine and the interface
come from there. The fork adds a web server, sign-in, a folder chooser and the
DSM window classes the interface needs. It does not run on a Synology; use the
original there. Modified by Netzwerkfreunde since December 2026; the commits show
what was changed and when.

Installation and settings: [ugreen/README.md](ugreen/README.md)

![The account page with the state of iCloud Photos and iCloud Drive (sample data)](docs/screenshot.png)

Several Apple accounts in one instance:

![Three Apple accounts, one of them syncing photos (sample data)](docs/screenshot-accounts.png)

Optional: iCloud albums as albums in UGREEN Photos, see
[Show the photos in UGREEN Photos](ugreen/README.md#show-the-photos-in-ugreen-photos):

![Six albums in UGREEN Photos, created by iCloud Sync (sample data)](docs/screenshot-ugreen-albums.png)

![The tab UGREEN Photos with the switch and the result of the last run (sample data)](docs/screenshot-ugreen-photos.png)

Optional: delete photos in iCloud that are saved on the NAS, see
[Free iCloud storage](ugreen/README.md#free-icloud-storage-optional):

![The tab Free iCloud storage after a scan (sample data)](docs/screenshot-free-icloud.png)

Optional: scheduled photo syncs only at certain hours:

![The tab Settings with the time window turned on (sample data)](docs/screenshot-time-window.png)

Two ways to sign in. NAS accounts are optional, see
[Sign-in with NAS users](ugreen/README.md#sign-in-with-nas-users):

| App password | NAS account |
|---|---|
| ![Sign-in page with one password field](docs/screenshot-login-app.png) | ![Sign-in page with NAS user name and password](docs/screenshot-login-nas.png) |

## Features

- iCloud Photos: library, albums, shared library, shared albums; optionally also
  the edited version of photos and videos, the second file of RAW+JPEG pairs,
  the video of a Live Photo and the settings of the iPhone camera (`.AAE`). Of the
  classic shared albums Apple only has reduced copies (photos about 2048 px,
  videos 720p)
- Albums also contain their photos from the shared library. The first sync reads
  once which photos belong to which album; for a big library this can take an hour
- Optional XMP file next to each photo with favorite (5 stars), title,
  description, keywords and the synced albums it is in. Files of other programs
  are never replaced
- iCloud Drive: download only or both ways
- Sign-in with the NAS account (UGOS name, password, 2FA). Users see only
  their own Apple accounts and sync into their own personal folder.
- Time window: optionally scheduled photo syncs only at certain hours, for
  example at night. A sync that is not finished then goes on in the next window; one
  started by hand runs at any time. iCloud Drive is not affected
- HTTPS, schedules, email and webhook notifications, also when the photo sync
  fails or photos stay missing. A failed photo sync is repeated after 10 minutes,
  then at growing intervals
- Upload to Immich with progress and remaining time; shared albums only if chosen,
  because reduced copies would appear next to the originals. Photos can be shown
  as the iPhone camera cropped them (16:9, 1:1); the files stay as they are
- [UGREEN Photos](ugreen/README.md#show-the-photos-in-ugreen-photos): shows the
  synced photos where they are; optionally every iCloud album becomes an album there
- Duplicates in the photo library are stored as hard links. On Btrfs, new
  photos that several accounts have in common, such as a Shared Library, need the
  space only once. Optionally, files saved twice before and the copies in Immich
  [share their space](ugreen/README.md#save-space-optional) after every sync
- Optionally [free iCloud storage](ugreen/README.md#free-icloud-storage-optional):
  photos older than a chosen time that are completely saved on the NAS go to
  "Recently Deleted" in iCloud, by hand or after every sync, all of them or only
  videos or RAW files of certain cameras. Off by default
- Different photos with the same name are all kept. If a file with the
  same name is already in a photo's place and has the same content, it is taken
  over instead of downloaded again
- Checks: warns before the download when the free space will not be enough,
  reports photos missing after a sync, finds missing or wrong-size files on request.
  A thorough check also finds damaged files with Apple's checksum

For details see the
[original README](https://github.com/Euphonique/iCloudSync#readme).

## Status

In use on a UGREEN NAS (amd64). The installation was also tested on Debian 13
(amd64), see [Other Docker hosts](ugreen/README.md#other-docker-hosts). arm64 is untested. UGREEN does not document
the sign-in for other apps, so a UGOS update can break it. The app password
still works then.

## License

The original: [MIT](LICENSE), © 2026 Pascal Pagel. This fork's changes: MIT,
© 2026 Netzwerkfreunde. The interface runs on [Ext JS 3.4.1](ugreen/web/ext/README.md),
which is GPLv3; the interface as a whole is therefore distributed under the
GPLv3. Bundled third-party software keeps its own
license, see [licenses](licenses/README.md).

## Disclaimer

Not affiliated with or endorsed by Apple, Synology or UGREEN. "Apple" and
"iCloud" are trademarks of Apple Inc., "Synology" of Synology Inc., "UGREEN"
and "UGOS" of UGREEN Group Limited.
