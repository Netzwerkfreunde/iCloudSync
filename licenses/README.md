# Third-party software

License texts of the bundled software that does not carry its own. In the
container image this folder is `/app/licenses`.

| Software | Version | License | Text |
|---|---|---|---|
| [Ext JS](https://cdnjs.cloudflare.com/ajax/libs/extjs/3.4.1-1/) | 3.4.1 | GPL-3.0 | [LICENSE-GPL-3.0.txt](../ugreen/web/ext/LICENSE-GPL-3.0.txt) |
| [certifi](https://github.com/certifi/python-certifi) | 2026.11.20 | MPL-2.0 | [certifi.txt](certifi.txt) |
| [charset_normalizer](https://github.com/jawah/charset_normalizer) | 3.3.2 | MIT | [charset_normalizer.txt](charset_normalizer.txt) |
| [idna](https://github.com/kjd/idna) | 3.22 | BSD-3-Clause | in `vendor/idna` |
| [pyicloud_ipd](https://github.com/icloud-photos-downloader/icloud_photos_downloader) | modified | MIT | [pyicloud_ipd.txt](pyicloud_ipd.txt) |
| [requests](https://github.com/psf/requests) | 2.34.2 | Apache-2.0 | in `vendor/requests` |
| [six](https://github.com/benjaminp/six) | 1.16.0 | MIT | [six.txt](six.txt) |
| [srp](https://github.com/cocagne/pysrp) | | MIT | [srp.txt](srp.txt) |
| [urllib3](https://github.com/urllib3/urllib3) | 2.8.1 | MIT | in `vendor/urllib3` |

`vendor` is `spk/icloudsync/src/lib/vendor`, in the image `/app/pkg/lib/vendor`.

## HEIC converter

The image uses Debian's `heif-convert` with libheif and libde265. Their license
texts are in the image under `/usr/share/doc/*/copyright`, their source code is
at [sources.debian.org](https://sources.debian.org/).

The repository also holds upstream's ready-made `heif-convert` for Synology
(`spk/icloudsync/src/bin/heif`), which is not in the image. According to
[build_heif.sh](../tools/heif/build_heif.sh), which builds it from the original
sources, it contains:

| Software | Version | License | Text |
|---|---|---|---|
| [libheif](https://github.com/strukturag/libheif/releases/tag/v1.23.7) | 1.23.7 | LGPL-3.0 | [LGPL-3.0.txt](LGPL-3.0.txt), with the GPL-3.0 above |
| [libde265](https://github.com/strukturag/libde265/releases/tag/v1.1.3) | 1.1.3 | LGPL-3.0 | [LGPL-3.0.txt](LGPL-3.0.txt), with the GPL-3.0 above |
| [libjpeg-turbo](https://github.com/libjpeg-turbo/libjpeg-turbo/releases/tag/3.2.2) | 3.2.2 | IJG, BSD-3-Clause | [libjpeg-turbo.md](libjpeg-turbo.md), [libjpeg-turbo-README.ijg](libjpeg-turbo-README.ijg) |
