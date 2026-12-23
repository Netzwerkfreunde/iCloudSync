# iCloud Sync for UGREEN NAS

Mirrors your iCloud Photos and iCloud Drive to a UGREEN NAS (UGOS Pro), so
your photos and files also live on storage you own. Runs as a Docker
container; it works on other Docker hosts too.

This is a fork of [Euphonique/iCloudSync](https://github.com/Euphonique/iCloudSync)
by Pascal Pagel, a package for Synology DSM. Its sync engine and user interface
are used unchanged; this fork adds what DSM provides there: web server,
sign-in, folder chooser and window toolkit. **It is not a Synology package**:
on a Synology, use the original.

**Installation and settings:** [ugreen/README.md](ugreen/README.md)

## What you get

- iCloud Photos (library, albums, shared library) and iCloud Drive, download
  only or both ways, per Apple account
- Sign-in with your NAS account (UGOS user name, password and 2FA); every NAS
  user sees only their own Apple accounts and syncs into their own personal
  folder
- HTTPS, schedules, email and webhook notifications, Immich integration
- Duplicates within the photo library are hard links, not copies

The features are described in detail in the
[original's README](https://github.com/Euphonique/iCloudSync#readme). What
differs from it is listed in [ugreen/README.md](ugreen/README.md).

## Status

Running on a UGREEN NAS (amd64) with a real Apple account and NAS sign-in.
arm64 is not tested. The NAS sign-in uses an interface UGREEN does not
document for other apps: an UGOS update can break it; the app password then
still works.

## License

The original and this fork's own code: [MIT](LICENSE), © Pascal Pagel and
contributors. The interface runs on [Ext JS 3.4.1](ugreen/web/ext/README.md),
which is GPLv3; the interface as a whole is therefore distributed under the
GPLv3. Vendored third-party code keeps its own license.

## Disclaimer

Not affiliated with or endorsed by Apple, Synology or UGREEN. "Apple" and
"iCloud" are trademarks of Apple Inc., "Synology" of Synology Inc., "UGREEN"
and "UGOS" of UGREEN Group Limited.
