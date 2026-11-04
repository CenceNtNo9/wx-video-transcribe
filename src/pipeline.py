# -*- coding: utf-8 -*-
"""
pipeline.py

端到端全自动流水线
1. 调用 resolver.js 逆向获取视频直链
2. 流式下载原画视频
3. FFmpeg 抽离 16kHz 单声道音轨
4. Whisper GPU 硬件加速转录
5. 生成适老排版 Word (.docx)、HTML 与 Markdown
"""

import os
import sys
import json
import shutil
import urllib.request
import subprocess
from pathlib import Path

# Ensure UTF-8 output on Windows
sys.stdout.reconfigure(encoding='utf-8')

CURRENT_DIR = Path(__file__).resolve().parent
ROOT_DIR = CURRENT_DIR.parent

try:
    from .docx_generator import export_docx, export_html, export_markdown
except ImportError:
    from docx_generator import export_docx, export_html, export_markdown

DEFAULT_MODEL_PATHS = [
    r"D:\Models\whisper\large-v3-turbo.pt",
    os.path.expanduser(r"~/.cache/whisper/large-v3-turbo.pt")
]

def resolve_video_info(wechat_url):
    resolver_js = CURRENT_DIR / "resolver.js"
    cmd = ["node", str(resolver_js), wechat_url]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8')
    if res.returncode != 0:
        raise RuntimeError(f"解析视频失败: {res.stderr.strip() or res.stdout.strip()}")
    return json.loads(res.stdout.strip())

def download_file(url, target_path):
    os.makedirs(os.path.dirname(target_path), exist_ok=True)
    req = urllib.request.Request(url, headers={
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    })
    with urllib.request.urlopen(req) as resp, open(target_path, 'wb') as out_f:
        total = int(resp.headers.get('content-length', 0))
        downloaded = 0
        chunk_size = 1024 * 1024
        while True:
            chunk = resp.read(chunk_size)
            if not chunk:
                break
            out_f.write(chunk)
            downloaded += len(chunk)
            if total > 0:
                percent = downloaded / total * 100
                sys.stdout.write(f"\r  下载进度: {percent:.1f}% ({downloaded / (1024*1024):.2f}/{total / (1024*1024):.2f} MB)")
                sys.stdout.flush()
    print()
    return target_path

def extract_audio(video_path, audio_path):
    os.makedirs(os.path.dirname(audio_path), exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-i", str(video_path),
        "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(audio_path)
    ]
    subprocess.run(cmd, capture_output=True, check=True)
    return audio_path

def transcribe_audio(audio_path, model_path_or_name=None, device=None):
    import torch
    import whisper

    if not device:
        device = "cuda" if torch.cuda.is_available() else "cpu"

    if not model_path_or_name:
        for p in DEFAULT_MODEL_PATHS:
            if os.path.exists(p):
                model_path_or_name = p
                break
        if not model_path_or_name:
            model_path_or_name = "turbo"

    print(f"  正在加载 Whisper 识别引擎: {model_path_or_name} [硬件设备: {device}]...")
    model = whisper.load_model(model_path_or_name, device=device)
    print("  开始全速识别音频流...")
    res = model.transcribe(str(audio_path), language="zh", verbose=False)
    return res

def structure_text_to_sections(raw_text):
    """
    轻量启发式分段：根据常见句号与语义停顿拆分为规范自然段
    """
    sentences = [s.strip() for s in raw_text.replace("！", "！\n").replace("。", "。\n").replace("？", "？\n").split("\n") if s.strip()]
    paragraphs = []
    current = []
    for s in sentences:
        current.append(s)
        if len("".join(current)) >= 180:
            paragraphs.append(("body", "".join(current)))
            current = []
    if current:
        paragraphs.append(("body", "".join(current)))
    return paragraphs

def run_pipeline(wechat_url, output_dir=r"D:\ADownload", custom_title=None):
    output_dir = Path(output_dir)
    os.makedirs(output_dir, exist_ok=True)

    print(f"\n[1/5] 解析微信视频分享链接: {wechat_url}")
    info = resolve_video_info(wechat_url)
    title = custom_title or info['title']
    print(f"  解析成功: 《{title}》 (VID: {info['vid']})")

    video_path = output_dir / f"{title}.mp4"
    audio_path = output_dir / f"{title}.wav"

    print(f"\n[2/5] 正在下载原画视频流 -> {video_path}")
    download_file(info['videoUrl'], str(video_path))

    print(f"\n[3/5] 提取无损音频轨 -> {audio_path}")
    extract_audio(video_path, audio_path)

    print(f"\n[4/5] 本地硬件加速语音转写...")
    transcribe_result = transcribe_audio(audio_path)
    raw_text = transcribe_result['text'].strip()

    print(f"\n[5/5] 生成适老排版 Word 及伴生文件...")
    sections = structure_text_to_sections(raw_text)

    docx_path = output_dir / f"{title}.docx"
    html_path = output_dir / f"{title}.html"
    md_path = output_dir / f"{title}.md"

    export_docx(title, sections, str(docx_path))
    export_html(title, sections, str(html_path))
    export_markdown(title, sections, str(md_path))

    print(f"\n流水线执行完毕！输出交付成果:")
    print(f"  - Word 文档: {docx_path}")
    print(f"  - HTML 页面: {html_path}")
    print(f"  - Markdown:  {md_path}")

    return {
        "title": title,
        "raw_text": raw_text,
        "docx_path": str(docx_path),
        "html_path": str(html_path),
        "md_path": str(md_path)
    }
