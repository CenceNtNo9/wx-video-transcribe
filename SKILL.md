---
name: wx-video-transcribe
version: "1.3.0"
description: Automatically resolve and download WeChat Channels/MP videos via Tencent Yuanbao first-party API (primary) with GreenVideo fallback, support direct local media transcription, extract audio with FFmpeg, transcribe using local Whisper GPU models, and format into elder-friendly Word (.docx), HTML, and Markdown transcripts. Trigger this skill whenever the user provides WeChat video links (e.g. weixin.qq.com/sph/...) or requests WeChat video-to-text processing.
---

# wx-video-transcribe — WeChat Channels Video-to-Text Pipeline

When the user shares one or more WeChat Channels video links (`https://weixin.qq.com/sph/...`) or asks to download, transcribe, and format WeChat videos for reading (especially for elders), **automatically trigger this skill's end-to-end pipeline**.

---

## 1. Environment & Configuration

- **Working Repository**: `<REPO_DIR>` (directory where `wx-video-transcribe` is cloned)
- **Default Output Directory**: `WX_OUTPUT_DIR` env var or `./output` (override with `-o` / `--output-dir`)
- **Whisper Model**: `WX_WHISPER_MODEL` env var, `--model` flag, `~/.cache/whisper/large-v3-turbo.pt`, or Whisper `turbo` (auto-selects CUDA if available, otherwise CPU)
- **Resolver Strategy (`--resolver auto`)**:
  - **Primary**: Tencent Yuanbao first-party API (`src/yuanbao_resolver.py`): uses `~/.config/wx-video-transcribe/yuanbao.cookie` (or `WX_YUANBAO_COOKIE` / `SPH_YUANBAO_COOKIE`) if present, otherwise automatically bridges to a logged-in `yuanbao.tencent.com` session in `ego-browser` (`src/yuanbao_ego_bridge.mjs`, zero cookie export, single-tab batch pre-resolution).
  - **Fallback**: Hardened GreenVideo (`src/resolver.js`, backoff retries + 2.5s batch cooldown) when neither Cookie nor logged-in `ego-browser` session is available.
  - **Local Media Bypass**: Passing any existing local media path (`.mp4`/`.mov`/`.mp3`/`.wav`/`.m4a`…) skips resolution and download completely.
- **Downloader**: Local `aria2c` (`~/.local/bin/aria2c` or `PATH`, automatic 429/503 step-down) with 8-thread HTTP Range fallback
- **Node.js**: `node` (v18+) for GreenVideo fallback encryption handshake

---

## 2. Core Execution Workflows

### Configure First-Party Yuanbao Cookie (Optional, One-Time Setup / Refresh)

```bash
python <REPO_DIR>/cli.py --save-cookie "<YUANBAO_COOKIE>"
```
Saves validated `hy_user` + `hy_token` Cookie to `~/.config/wx-video-transcribe/yuanbao.cookie` without echoing secrets. (Skip this step if using `ego-browser` with `yuanbao.tencent.com` signed in.)

### Recommended Agent Workflow (Single, Batch, or Local Media; Zero Duplicate Writes)

1. **Resolve, download, extract audio, and transcribe (skip draft `.docx`)**:
   - Single URL or local file:
     ```bash
     python <REPO_DIR>/cli.py "<URL_OR_LOCAL_FILE>" --output-dir "<OUTPUT_DIR>" --raw-out "<SCRATCH_DIR>/raw_transcript.txt" --skip-docx
     ```
   - Multiple URLs / local files (loads Whisper model **once** lazily across all items):
     ```bash
     python <REPO_DIR>/cli.py "<INPUT1>" "<INPUT2>" "<INPUT3>" --output-dir "<OUTPUT_DIR>" --raw-dir "<SCRATCH_DIR>" --skip-docx
     ```
   - Outputs written into `<SCRATCH_DIR>` (never `<OUTPUT_DIR>`):
     - `raw_transcript.txt` (or `v1_raw.txt`, `v2_raw.txt`… + `batch_summary.json` in batch mode)
     - `.meta.json` containing `title`, `vid`, `resolver`, `author`, `suggested_docx_path`, `audio_cache_path`, and timestamped `segments`
     - Lightweight 48kbps mono `.mp3` audio cache right alongside `.txt` (disable via `--no-audio-cache`). If any ASR phrase looks ambiguous during proofreading, slice a few seconds locally with `ffmpeg -ss ... -t ... -c copy` and inspect directly — never re-download from the remote link.

2. **Proofread & Structure**:
   - Read raw transcript(s) (punctuated Simplified Chinese, `condition_on_previous_text=False` + `carry_initial_prompt=True`).
   - Fix remaining ASR homophones, add clear section headings (`heading`), body paragraphs (`body`), and key quotes (`quote`), then write `<SCRATCH_DIR>/polished.json` (or `v1_polished.json`…):
     ```json
     {
       "title": "Clean Title",
       "items": [
         ["heading", "一、小标题"],
         ["body", "正文段落……"],
         ["quote", "“核心金句。”"]
       ]
     }
     ```

3. **Render Final Elder-Friendly `.docx` Directly via CLI** (supports one or multiple JSONs in one call):
   ```bash
   python <REPO_DIR>/cli.py --render-json "<SCRATCH_DIR>/v1_polished.json" "<SCRATCH_DIR>/v2_polished.json" --output-dir "<OUTPUT_DIR>"
   ```

4. **Emit IDE Preview Artifact**:
   - Write `transcript.md` into the conversation's artifact directory for instant in-IDE preview.

### Direct One-Shot Execution (Unattended)

```bash
python <REPO_DIR>/cli.py "<INPUT1>" "<INPUT2>" --output-dir "<OUTPUT_DIR>"
```

---

## 3. Formatting Standards for Elders

- **Body Font**: 14pt Microsoft YaHei (微软雅黑), line spacing 1.45, 28pt first-line indent.
- **Title**: 22pt Bold, centered with divider line (`keep_with_next`).
- **Section Headings**: 16pt Bold with distinct contrast (`keep_with_next`).
- **Key Quotes & Reflections**: 14.5pt Kaiti (楷体) with margin indents.
- **Deliverables**: Only `.docx` in `<OUTPUT_DIR>` for Word/WPS opening; `.md` only as an IDE Artifact in the conversation artifact directory.
