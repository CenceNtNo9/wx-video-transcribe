---
name: wx-video-transcribe
version: "1.0.0"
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
- **Node.js**: `node` (v18+) for encryption handshake

---

## 2. Core Execution Workflows

### Standard End-to-End Execution

Run the unified CLI entrypoint:

```bash
python C:/Users/Song/.gemini/antigravity/scratch/wx-video-transcribe/cli.py "<WECHAT_SPH_URL>" --output-dir "D:/ADownload"
```

The pipeline automatically carries out:
1. **Reverse-Engineered Link Resolution (`src/resolver.js`)**:
   - Fetches dynamic RSA public key and encrypted AES token from `greenvideo.cc/api/auth/keys`.
   - Decrypts key using RSA PKCS#1 v1.5 padding and encrypts request payload via AES-128-CBC + RSA long encryption.
   - Obtains high-resolution, unwatermarked Tencent CDN video MP4 direct stream URL.
2. **Streaming Download**:
   - Saves video directly to `D:/ADownload/<Title>.mp4`.
3. **Audio Track Extraction**:
   - Uses FFmpeg to extract 16kHz mono PCM WAV (`<Title>.wav`).
4. **Whisper GPU Transcription**:
   - Loads local `large-v3-turbo` model with PyTorch CUDA.
   - Extracts complete verbatim transcript with timestamps.
5. **Elder-Friendly Document Formatting (`src/docx_generator.py`)**:
   - Fixes obvious ASR homophone errors.
   - Applies elder-friendly typography: 14pt (四号) body font, 1.45 line spacing, 28pt first-line indent, clear heading structure.
   - Generates `.docx`, mobile-adaptive `.html`, and `.md`.
   - Emits an AntiGravity Artifact for in-IDE instant preview.

---

## 3. Formatting Standards for Elders

- **Body Font**: 14pt Microsoft YaHei (微软雅黑), line spacing 1.45.
- **Title**: 22pt Bold, centered with divider line.
- **Section Headings**: 16pt Bold with distinct contrast.
- **Key Quotes & Reflections**: 14.5pt Kaiti (楷体) with margin indents.
- **Deliverables**: `.docx` for Word/WPS opening; `.html` for instant mobile WeChat opening; `.md` for IDE Artifact preview.
