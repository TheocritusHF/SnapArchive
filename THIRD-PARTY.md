# Third-party dependencies and source provenance

No gallery-dl implementation, TikTok application, creator media, Python virtual environment, Node modules or downloaded dependency wheel is vendored in this repository. The Discord bridge is the SnapArchive adapter developed for this project; a host application's licensing/compatibility must be reviewed separately before combining/distributing its code.

| Component | How used | Review source |
|---|---|---|
| Python 3.12 | Runtime, stdlib | https://docs.python.org/3.12/license.html |
| yt-dlp 2026.08.19 | Installed from PyPI; reviewed Python source adapter | https://github.com/yt-dlp/yt-dlp/blob/2026.08.19/LICENSE and release wheel license files |
| FFmpeg/ffprobe | OS-installed executables | https://ffmpeg.org/legal.html ; actual build configuration and packaged notices matter |
| Node.js | Tests/optional Discord host runtime | https://github.com/nodejs/node/blob/main/LICENSE |
| GitHub Actions | CI services referenced by commit | Official actions repositories linked from workflow comments |

The reviewed yt-dlp source wheel contains an Unlicense text. Its wheel may also contain other dependency notices. Do not generalize that to every executable/build/distribution. Docker installs the Debian FFmpeg package; its build-dependent notices remain in that image. No FFmpeg binaries are distributed in the source ZIP.

Origin: this clean repository is derived from the SnapArchive 0.6.0 candidate package and its synthetic tests, plus the isolated 0.6.1 streaming guard and subsequent development. It is not a fork of gallery-dl. The [project license](LICENSE) applies to SnapArchive code and documentation; the components above retain their own terms. This inventory is preparation evidence, not a legal determination or SBOM for a built image.
