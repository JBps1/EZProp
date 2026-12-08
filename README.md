<p align="center"><img width="960" src="docs/ezprop-banner.svg" alt="EZProp: turn long videos into clips worth sharing"></p>

# EZProp

Turn long recordings into captioned clips you can review before exporting. EZProp runs on your Windows PC; the browser is just the interface.

**[Quick start](#quick-start) · [Features](#features) · [Setup guide](docs/setup.md) · [Third-party notices](docs/notices.md)**

## Quick start

1. Install [Git for Windows](https://git-scm.com/downloads/win) if needed, then clone the repository:
   ```powershell
   git clone https://github.com/TrueArya/EZProp.git
   cd EZProp
   ```
2. Double-click **Start EzProp.cmd**. Approve the one-time setup if prompted. It reuses compatible tools and installs only missing essentials. No separate EZProp installer or API key.
3. Open **Home → Try a sample**, or upload an MP4 under **Add video**. Generate clips, review them under **Needs review**, then export from **Approved**.

If the browser doesn’t open, visit [localhost:5000](http://localhost:5000). For manual dependency setup, [see the setup guide](docs/setup.md).

## Features

| Area | What you can do |
| --- | --- |
| **Discover** | Browse public feeds, search video archives, and find publishers to follow. Existing results stay usable while archives refresh. |
| **Generate** | Transcribe locally, set clip lengths and caption styles, and generate draft cuts without a ranking model. |
| **Review** | Approve, reject, or restore cuts before exporting. Check captions and context before sharing. |
| **Export** | Save vertical, square, or landscape video, with separate SRT captions when configured. |

**Optional tools:** Run **EZProp Optional Tools.cmd** for NVIDIA speaker colors, YouTube import support, or Ollama ranking. The Qwen model is a separate download with its own commercial-use terms. [See the notices](docs/notices.md).

## Updating

Close EZProp and make sure no clip jobs are running, then run `git pull` from your EZProp folder. Start the app again. Keep `data/`, `.env`, and `.streamlit/secrets.toml`; these are local files and aren’t part of the repository. Compatible toolkits are reused.

## Project layout

- `src/`: application, local server, clip pipeline, and setup helpers
- `assets/`: the studio’s look and icons, manual clip editor, and built-in sample
- `requirements/`: Windows dependency lists
- `docs/`: setup and third-party notices
- `tests/`: regression tests (run `.\.venv\Scripts\python.exe tests\run_tests.py` after [manual dependency setup](docs/setup.md))

Your footage stays on the PC with the default local providers. Public discovery and first-run downloads use the internet. Hosted transcription or publishing requires separate setup. Read the [privacy and attribution notes](docs/notices.md) before sharing clips.
