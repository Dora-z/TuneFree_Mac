<p align="center">
  <img src="assets/icon.png" width="128" alt="TuneFree icon">
</p>

<h1 align="center">TuneFree for Mac</h1>

<p align="center">
  <b>Turn encrypted QQ Music downloads (<code>.mflac</code> / <code>.mgg</code>) into <code>MP3</code> / <code>FLAC</code> that any player can open.</b><br>
  Native macOS app · decrypts locally · QQ Music doesn't need to be running
</p>

<p align="center">
  <a href="https://github.com/Dora-z/TuneFree_Mac/releases/latest"><img src="https://img.shields.io/github/v/release/Dora-z/TuneFree_Mac?color=2ea043&label=release" alt="Release"></a>
  <img src="https://img.shields.io/badge/macOS-14%2B-111?logo=apple" alt="macOS 14+">
  <img src="https://img.shields.io/badge/chip-Apple%20Silicon%20%7C%20Intel-6e7781" alt="Apple Silicon | Intel">
  <a href="LICENSE"><img src="https://img.shields.io/github/license/Dora-z/TuneFree_Mac?color=8957e5" alt="License"></a>
</p>

<p align="center">
  <a href="https://github.com/Dora-z/TuneFree_Mac/releases/latest"><b>⬇️ Download</b></a> · <a href="README.md">中文</a>
</p>

<p align="center">
  <img src="assets/screenshot-home.png" width="860" alt="TuneFree home screen with album covers and import controls">
</p>

**3.3.1** reduces the download to 7.9 MB on Apple silicon and 13.1 MB on Intel. Once installed, the updater shows the release notes for every version since the one you have. [Release notes](https://github.com/Dora-z/TuneFree_Mac/releases/tag/v3.3.1)

## What it does

Some tracks downloaded in QQ Music come in encrypted containers that only QQ Music can play:

| Extension | What it really is |
|---|---|
| `.mflac` / `.mflac0` | encrypted `FLAC` (lossless) |
| `.mgg` / `.mgg1` / `.mggl` | encrypted `OGG` |
| `.qmcflac` / `.qmcogg` / `.qmc0` / `.qmc3` | older client formats |

TuneFree restores them to plain audio on your own Mac and converts them to `MP3`:

```
.mflac / .mgg  ──decrypt──▶  .flac / .ogg  ──encode──▶  .mp3
```

## Three steps

1. From [Releases](https://github.com/Dora-z/TuneFree_Mac/releases/latest), download the DMG for your chip and drag TuneFree into Applications
   - Apple silicon (M1 / M2 / M3 / M4…): `TuneFree-…-arm64.dmg`
   - Intel: `TuneFree-…-x86_64.dmg`
   - Not sure? Apple menu → About This Mac: "Chip: Apple …" means Apple silicon, "Processor: Intel …" means Intel
2. Open TuneFree and drop song files or folders onto the window. You can also click "选择文件或文件夹…" to browse or "打开 QQ音乐下载目录" to open your QQ Music downloads
3. Pick output format and bitrate, press **Start**, then "Open in Finder" when it's done

The app bundles its own Python runtime and ffmpeg — **nothing else to install**.

<p align="center">
  <img src="assets/screenshot-done.png" width="860" alt="Completed conversion with checkmarks on the covers and a summary in the sidebar">
</p>

## Features

- 🖼 **Cover wall**: as soon as a folder is opened, every song's album cover is looked up by its ID and laid out in the window (first time online, cached afterwards); conversion progress is drawn right on the covers
- 💿 **Album previews on the home screen**: samples covers from the QQ Music downloads folder and rotates them while the home screen is active
- 🎵 Batch processing, walks subfolders
- 🎚 MP3 only / MP3 + lossless FLAC / lossless only. MP3 supports 128k, 192k and 320k. Lossless only keeps FLAC files and still converts lossy OGG tracks to MP3.
- 🏷 **Complete tags**: looks the song up on QQ Music by its ID — title, all artists, album, year, track number, genre, label — and embeds the **800×800 album cover** and **lyrics** (optional `.lrc` file for synced lyrics). A result is only used if title, artist and duration match the file (when it was found by the song ID stored in the file and the length matches, a renamed artist, an alias or a typo in the file's tags doesn't block it); otherwise the file's own tags and the `Artist-Title` file name are used
- ✅ Optional container checks (OGG page CRC, FLAC STREAMINFO, MP3 frame headers)
- ⚡ Skips unchanged tracks when overwriting is off. Parallel encoding defaults to half the CPU cores and scales down under load. Adjust the limit under Options in the sidebar.
- 📋 Live per-track status, failure reasons with suggestions, full log
- ⚙️ Settings page (gear at the top right, or ⌘,): version, repository link, update check, appearance, completion alert, environment status, cover cache
- 🌗 Light and dark mode follow the system (or pick one in Settings)
- 🔔 Automatic update check + **one-click update**: "立即更新" downloads the right installer, verifies it against GitHub's SHA-256, replaces the app and relaunches — no trip to System Settings (turn off auto-check in Settings ⌘,, or check manually via the app menu)
- 📖 First-launch guide with usage notes and disclaimer, available later from the Help menu

<p align="center">
  <img src="assets/screenshot-library.png" width="860" alt="TuneFree workspace with the cover wall and export settings">
</p>

## Requirements

- macOS 14 (Sonoma) or later
- Apple silicon or Intel Macs (separate `arm64` / `x86_64` downloads)
- Files in the newer `musicex` layout need QQ Music to have been **logged in on this Mac** (it doesn't need to be running)

## First launch

The app isn't notarized, so macOS blocks it the first time: in Applications, **right-click TuneFree → Open → Open**. If it still won't open, go to System Settings → Privacy & Security and click "Open Anyway". You only do this once — later updates installed with the in-app "立即更新" button (from 2.1.3-mac.12) aren't blocked.

## FAQ

**"Can't get key" / "login expired"** — `musicex` files don't carry their key. TuneFree reads QQ Music's local login state and asks QQ Music's official API for that song's key. Log in to QQ Music once, then press "再次转换" (Convert again). Files forwarded from someone else can't be decrypted, because the key is bound to the account that downloaded them.

**QQ Music from the App Store: the permission prompt flashes and disappears, every song fails** — the App Store version is sandboxed, so its songs and login live in its private container, and macOS's "access data from other apps" prompt only lasts as long as the process that asked. Open System Settings → Privacy & Security → **Full Disk Access** and turn TuneFree on (click "+" to add it if it's not listed). TuneFree shows a banner with a direct link when it detects this.

**How do I avoid converting the same songs twice?** Turn off “覆盖已有文件” (overwrite existing files). TuneFree keeps path hashes, file sizes, modification times and export settings in a hidden `.tunefree.sqlite3` file in the output folder. It checks existing files before reusing them. For older exports without an index, only the filename and container can be checked. Enable overwriting to rebuild them with new settings.

**Does it upload my music?** No. It talks to QQ Music's official API for two things: the key for `musicex` files (required to decrypt), and tag lookup by song ID (cover, album, lyrics; no login). Turn off "联网补全标签" (online tags) under Advanced, or pass `--no-online-tags`, to skip the tag lookup.

## Build from source

Needs only the Xcode Command Line Tools (`xcode-select --install`):

```bash
git clone https://github.com/Dora-z/TuneFree_Mac.git
cd TuneFree_Mac/macos
bash app/build.sh                 # both chips → dist/<arch>/TuneFree.app and dist/TuneFree-<version>-<arch>.dmg
bash app/build.sh --arch x86_64   # Intel only (cross-built via Rosetta on Apple silicon)
```

CLI usage, the `--json` event protocol and the Python API are documented in [macos/README.md](macos/README.md) (Chinese).

## How it works

No process injection: the algorithms are reimplemented locally. The file footer yields the ekey → TC-TEA derives the key → QMC2's Map / RC4 cipher restores the audio; legacy QMC1 uses a fixed XOR table. Decryption runs at 600+ MB/s for both the Map and RC4 ciphers (well under 0.1 s per song); almost all the time goes to the ffmpeg encode.

## Disclaimer

For **personal study and use** only: decrypt music you legally downloaded, to play on devices you own. Do not use it for redistribution or commercial purposes. You are responsible for how you use it.

## License & credits

[MIT License](LICENSE). The license covers the code; it does not change the usage limits above.

- Based on [zksbx/TuneFree](https://github.com/zksbx/TuneFree) (the Windows version).
  Since 3.0.0 this project uses its own version numbers (earlier `2.1.3-mac.N` releases followed the original repo's numbering)
- [FFmpeg](https://ffmpeg.org/) + [LAME](https://lame.sourceforge.io/) — audio processing and MP3 encoding. [Download the sources and build script for 3.3.1](https://github.com/Dora-z/TuneFree_Mac/releases/download/v3.3.1/TuneFree-3.3.1-audio-sources.tar)
- [Unlock Music](https://github.com/unlock-music/unlock-music) — format research
- [PyInstaller](https://pyinstaller.org/) — bundling the Python runtime
