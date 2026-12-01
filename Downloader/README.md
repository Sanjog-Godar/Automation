# MultiGrab

A desktop application for downloading videos from YouTube, Instagram, TikTok, Twitter/X,
Facebook, Reddit, Pinterest and any other site yt-dlp supports. Paste URLs, choose a
quality, and the files download in parallel with live progress.

Written in Python with CustomTkinter for the interface and yt-dlp as the download engine.

## Features

- Accepts many URLs at once, separated by newlines, commas or spaces
- Fetches title, thumbnail, duration and file size before downloading
- Quality selection per video, with an option to apply one quality to the whole list
- Parallel downloads, 1 to 8 at a time
- Output as MP4, MKV, WebM or MP3
- Filename templates using yt-dlp syntax
- Optional subtitles, thumbnails and embedded metadata
- Authentication through cookies read from an installed browser, or from an exported
  cookies.txt file
- Failed downloads retry up to three times with a short backoff
- Settings are saved to `~/.multigrab/settings.json` and restored on start

## Requirements

- Python 3.11 or newer (yt-dlp no longer installs on 3.9; developed and tested on 3.12)
- FFmpeg on PATH, needed to merge separate video and audio streams into one file

## Installation

```bash
git clone https://github.com/Sanjog-Godar/Automation.git
cd Automation/Downloader
pip install -r requirements.txt
```

FFmpeg:

```bash
# Windows (Chocolatey)
choco install ffmpeg

# macOS
brew install ffmpeg

# Ubuntu / Debian
sudo apt install ffmpeg

# Fedora
sudo dnf install ffmpeg

# Arch
sudo pacman -S ffmpeg
```

Confirm it is visible to the app with `ffmpeg -version` before starting MultiGrab.
On Windows the download from https://ffmpeg.org/download.html works too, as long as the
`bin` folder is added to PATH.

## Running

```bash
python main.py
```

## Usage

1. Paste video URLs into the input box, one per line or separated by commas.
2. Click **Add Links**. Each video appears in the list while its metadata loads.
3. Pick a quality for a video, or use **Apply to All** for the whole list.
4. Open **Settings** if you want to change the download folder, format or filename template.
5. Click **Download All** and follow the progress bars.

Downloads that finish are removed from the list after two seconds. The X button on a row
cancels an active download or removes a finished one.

## Settings

| Setting | What it does |
| --- | --- |
| Download Folder | Where files are saved. Defaults to `~/Downloads/MultiGrab`. |
| Output Format | MP4, MKV, WebM or MP3. MP3 extracts audio only. |
| Filename Template | yt-dlp output template, for example `%(uploader)s - %(title)s.%(ext)s`. |
| Preferred Quality | Default selection when a video's formats are known. |
| Simultaneous Downloads | Number of parallel workers, 1 to 8. |
| Download Subtitles | Saves available subtitles next to the video. |
| Download Thumbnails | Saves the thumbnail image. |
| Embed Metadata | Writes title, uploader and date into the file. |
| Browser Cookies | Reads cookies straight from Chrome, Firefox, Edge, Safari or Opera. |
| Cookies File | Path to an exported cookies.txt. Takes precedence over browser cookies. |

### Filename templates

```text
%(title)s.%(ext)s                              # title only
%(upload_date)s - %(title)s.%(ext)s            # date prefix
%(uploader)s/%(title)s.%(ext)s                 # one folder per uploader
```

The full list of fields is in the
[yt-dlp output template documentation](https://github.com/yt-dlp/yt-dlp#output-template).

## Cookies

Some sites refuse anonymous requests. For those, give MultiGrab a logged-in session:

- **Browser Cookies** reads the cookie database of the selected browser, so you need to be
  signed in to the site in that browser.
- **Cookies File** reads a Netscape-format `cookies.txt`, which you can export with a
  browser extension such as "Get cookies.txt LOCALLY". This is the more reliable option,
  because it does not depend on how the browser stores or encrypts its cookies.

Cookies are only read when a download or metadata fetch runs, and only if one of these
settings is filled in.

### Instagram

Instagram only serves media to clients that behave like a real browser, and it stopped
including video URLs in page HTML. Recent yt-dlp versions handle this by impersonating a
browser, which requires the `curl_cffi` package; both are in `requirements.txt`. With them
installed, public reels usually resolve without any cookies.

If a post still fails with "login required" or a rate-limit message, the account or post
needs a session: set **Browser Cookies** while signed in to Instagram, or use a
`cookies.txt` file.

There is also a fallback downloader for Instagram in `platform_downloaders.py`. It queries
Instagram's media API directly and works from some connections, but Instagram rate-limits
it per IP, so it is not a substitute for cookies.

## Troubleshooting

**"Login required" or "rate limit reached"**
Provide cookies as described above. Also make sure yt-dlp is current: `pip install -U yt-dlp`.
Instagram changes its endpoints often, and old yt-dlp builds fail on it.

**FFmpeg not found**
FFmpeg is either missing or not on PATH. Install it, open a new terminal so the PATH change
takes effect, and restart the app. Without it, downloads that need a separate audio stream
cannot be merged.

**No downloadable formats found**
The URL is not a video, the post was deleted, or the site returned a page instead of media.
Open the URL in a browser to check, then retry with cookies enabled.

**Slow downloads**
Lower the number of simultaneous downloads, since some platforms throttle parallel requests
from one address.

**The app does not start**
Check `python --version` reports 3.11 or newer, then reinstall the dependencies with
`pip install -r requirements.txt`. Errors are printed in the terminal the app was started
from.

## Project layout

```text
Downloader/
├── main.py                  # entry point, wires the GUI to the download manager
├── gui.py                   # CustomTkinter windows, video rows, settings dialog
├── downloader.py            # yt-dlp wrapper, worker pool, progress queue
├── platform_downloaders.py  # Instagram and TikTok fallbacks
├── models.py                # VideoItem and DownloadStatus
├── config.py                # Settings dataclass and persistence
├── utils.py                 # URL parsing, platform detection, formatting helpers
├── test_basic.py            # tests for parsing, formatting and quality selection
├── test_installation.py     # environment checks
├── test_platform_downloaders.py
└── requirements.txt
```

Downloads and UI updates cross threads through a queue, so the interface stays responsive
while files are being fetched.

## Legal

This tool is for personal use with content you have the right to download. You are
responsible for following the copyright rules and terms of service of the sites you use it
with.

## Credits

- [yt-dlp](https://github.com/yt-dlp/yt-dlp) for the download engine
- [CustomTkinter](https://github.com/TomSchimansky/CustomTkinter) for the interface
- [FFmpeg](https://ffmpeg.org/) for muxing and audio extraction
