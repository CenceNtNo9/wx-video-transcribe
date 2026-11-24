---
name: wx-video-transcribe
version: "1.1.0"
description: Automatically resolve and download WeChat Channels/MP videos via reverse-engineered encryption protocols, extract audio with FFmpeg, transcribe using local Whisper GPU models, and format into elder-friendly Word (.docx), HTML, and Markdown transcripts. Trigger this skill whenever the user provides WeChat video links (e.g. weixin.qq.com/sph/...) or requests WeChat video-to-text processing.
---

# wx-video-transcribe — WeChat Channels Video-to-Text Pipeline

When the user shares a WeChat Channels video link (`https://weixin.qq.com/sph/...`) or asks to download a WeChat video, transcribe it, and format it for reading (especially for elders), **automatically trigger this skill's end-to-end pipeline**.

---

## 1. Environment & Paths

- **Working Repository**: `C:/Users/Song/.gemini/antigravity/scratch/wx-video-transcribe`
- **Default Output Directory**: `D:/ADownload/`
- **Whisper Model Path**: `D:/Models/whisper/large-v3-turbo.pt` (or `~/.cache/whisper/`)
- **GPU Device**: CUDA (NVIDIA GeForce RTX 5080)
- **Downloader**: Local IDM (`C:\Program Files (x86)\Internet Download Manager\IDMan.exe`) with Win32 event-driven arrival wait & multi-threaded Range fallback
- **Node.js**: `node` (v18+) for encryption handshake

---

## 2. Core Execution Workflows

### Recommended Agent Workflow (Zero Duplicate Writes)

When the agent will proofread ASR homophones and structure headings/quotes before delivering the final `.docx`:

1. **Resolve, IDM-download, extract audio, and transcribe (skip draft `.docx`)**:
   ```bash
   python C:/Users/Song/.gemini/antigravity/scratch/wx-video-transcribe/cli.py "<WECHAT_SPH_URL>" --output-dir "D:/ADownload" --raw-out "<SCRATCH_DIR>/raw_transcript.txt" --skip-docx
   ```
   This also writes `<SCRATCH_DIR>/raw_transcript.meta.json` with `title`, `vid`, `suggested_docx_path`, and timestamped `segments`.
2. **Proofread & Structure**:
   - Read `raw_transcript.txt` (already punctuated in Simplified Chinese via Whisper `initial_prompt`).
   - Fix remaining ASR homophones, add clear section headings (`heading`), body paragraphs (`body`), and key quotes (`quote`), then write `<SCRATCH_DIR>/polished.json`:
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
3. **Render Final Elder-Friendly `.docx` Directly via CLI** (no ad-hoc `polish_docx.py` scripts needed):
   ```bash
   python C:/Users/Song/.gemini/antigravity/scratch/wx-video-transcribe/cli.py --render-json "<SCRATCH_DIR>/polished.json" --output-dir "D:/ADownload"
   ```
4. **Emit IDE Preview Artifact**:
   - Write `transcript.md` into the conversation's artifact directory for instant in-IDE preview.

### Direct One-Shot Execution (Unattended)

```bash
python C:/Users/Song/.gemini/antigravity/scratch/wx-video-transcribe/cli.py "<WECHAT_SPH_URL>" --output-dir "D:/ADownload"
```

### Pipeline Stages

1. **Reverse-Engineered Link Resolution (`src/resolver.js`)**:
   - Fetches dynamic RSA public key and encrypted AES token from `greenvideo.cc/api/auth/keys`.
   - Encrypts payload via AES-128-CBC + 117-byte chunked RSA PKCS#1 v1.5 (`rsaEncryptLong`) with 20s timeout.
   - Automatically refreshes keys and retries on GreenVideo `code: 530` key-rotation errors (up to 2 retries).
   - Strips `#hashtags`, control characters, decorative emojis, and URI/Windows-unsafe characters from `title`.
2. **IDM High-Speed Download & Auto-Cleanup**:
   - Uses pure ASCII temp filenames (`<vid>.mp4` / `<vid>.wav`) inside a temporary directory to avoid path/encoding pitfalls.
   - Dispatches download to local IDM and waits via Win32 `FindFirstChangeNotificationW` + `WaitForSingleObject` with byte-size & file-lock verification; falls back to 8-thread HTTP Range download if IDM is unavailable.
   - Automatically cleans up `.mp4`/`.wav` after transcription (unless `--keep-extras` is explicitly passed).
3. **Whisper GPU Transcription**:
   - Loads local `large-v3-turbo` model on CUDA (`fp16=True`) with Simplified Chinese punctuation `initial_prompt`.
4. **Elder-Friendly Document Formatting (`src/docx_generator.py`)**:
   - Single-node OOXML `<w:rFonts>` formatting, `keep_with_next` on title/headings to prevent orphan headings, HTML-escaped optional exports.
   - **Only keeps `.docx` in `D:/ADownload/`** (do NOT leave `.mp4`, `.wav`, `.html`, or `.md` in `D:/ADownload/`).

---

## 3. Formatting Standards for Elders

- **Body Font**: 14pt Microsoft YaHei (微软雅黑), line spacing 1.45, 28pt first-line indent.
- **Title**: 22pt Bold, centered with divider line (`keep_with_next`).
- **Section Headings**: 16pt Bold with distinct contrast (`keep_with_next`).
- **Key Quotes & Reflections**: 14.5pt Kaiti (楷体) with margin indents.
- **Deliverables**: Only `.docx` in `D:/ADownload/` for Word/WPS opening; `.md` only as an IDE Artifact in the conversation artifact directory.
