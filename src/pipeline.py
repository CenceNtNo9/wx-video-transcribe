# -*- coding: utf-8 -*-
"""
pipeline.py

端到端全自动流水线
1. 双源视频号解析：优先腾讯元宝第一方接口（需本机 Cookie），未配置或失效时自动降级至 GreenVideo（带退避重试与批量节流）
2. 支持直接传入本地音视频文件（.mp4/.mov/.mp3/.wav 等），跳过解析与下载直达转写
3. 优先调用本机魔改版 aria2c 多线程高速下载原画视频（429/503 自动降档 + Python 多线程 Range 兜底）
4. FFmpeg 抽离 16kHz 单声道音轨（支持在 scratch 目录留存轻量 MP3 缓存供精校复听）
5. Whisper GPU 硬件加速转录（支持多链接批处理单次惰性加载模型，内置简体中文标点引导并抑制跨窗幻觉）
6. 生成适老排版 Word (.docx)，可选输出 HTML 与 Markdown，支持从校对后 JSON 批量渲染
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# Ensure UTF-8 output on Windows
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

CURRENT_DIR = Path(__file__).resolve().parent
ROOT_DIR = CURRENT_DIR.parent

try:
    from .docx_generator import export_docx, export_html, export_markdown
    from .yuanbao_resolver import (
        YuanbaoCookieExpiredError,
        YuanbaoCookieMissingError,
        YuanbaoResolveError,
        batch_prefetch_via_ego,
        default_cookie_path,
        resolve_with_yuanbao,
        save_cookie,
    )
except ImportError:
    from docx_generator import export_docx, export_html, export_markdown
    from yuanbao_resolver import (
        YuanbaoCookieExpiredError,
        YuanbaoCookieMissingError,
        YuanbaoResolveError,
        batch_prefetch_via_ego,
        default_cookie_path,
        resolve_with_yuanbao,
        save_cookie,
    )

DEFAULT_OUTPUT_DIR = os.environ.get("WX_OUTPUT_DIR") or "./output"
DEFAULT_MODEL_PATHS = [
    os.path.expanduser(r"~/.cache/whisper/large-v3-turbo.pt"),
]

CUSTOM_ARIA2C_PATH = Path.home() / ".local" / "bin" / ("aria2c.exe" if os.name == "nt" else "aria2c")
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
DEFAULT_WHISPER_PROMPT = "以下是普通话的句子，请使用简体中文，并加上规范的中文标点符号。"
GREENVIDEO_BATCH_COOLDOWN_SEC = 2.5


def sanitize_title(raw_title, fallback="wechat_video"):
    """清理 #hashtag、控制字符、修饰 Emoji 与 Windows/URI 不安全字符，并控制最大长度。"""
    cleaned = re.sub(r"#[^\s#]+", "", raw_title or "")
    cleaned = cleaned.replace("#", "")
    # 清理控制字符、变体选择符、零宽连接符以及常见修饰 Emoji/象形符号
    cleaned = re.sub(r"[\x00-\x1f\x7f\ufe0e\ufe0f\u200d]", "", cleaned)
    cleaned = re.sub(r"[\U00010000-\U0010ffff\u203c\u2049\u2600-\u27bf]", "", cleaned)
    cleaned = re.sub(r'[\\/:*?"<>|]', "_", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if re.fullmatch(r"[_\s.]*", cleaned):
        cleaned = ""
    if len(cleaned) > 80:
        cleaned = cleaned[:80].strip(" .")
    return cleaned or fallback


def _safe_ascii_stem(vid, fallback="media"):
    stem = re.sub(r"[^A-Za-z0-9_-]", "", str(vid or ""))
    return stem or fallback


def is_local_media_input(source: str) -> bool:
    """判断输入是否为已存在的本地音视频文件路径。"""
    if not source:
        return False
    s = source.strip()
    if re.match(r"^https?://", s, flags=re.I):
        return False
    try:
        return Path(s).expanduser().is_file()
    except OSError:
        return False


def _resolve_with_greenvideo(wechat_url):
    resolver_js = CURRENT_DIR / "resolver.js"
    cmd = ["node", str(resolver_js), wechat_url]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=90)
    if res.returncode != 0:
        raise RuntimeError(f"GreenVideo 解析失败: {res.stderr.strip() or res.stdout.strip()}")
    info = json.loads(res.stdout.strip())
    info.setdefault("resolver", "greenvideo")
    return info


def resolve_video_info(wechat_url, resolver="auto", cookie_file=None):
    """
    解析微信视频号分享链接：
    - auto: 优先腾讯元宝第一方接口；未配 Cookie 或失效时自动降级至 GreenVideo 备用源。
    - yuanbao: 仅使用腾讯元宝接口。
    - greenvideo: 仅使用 GreenVideo 接口。
    """
    mode = (resolver or "auto").strip().lower()
    if mode == "greenvideo":
        return _resolve_with_greenvideo(wechat_url)

    if mode == "yuanbao":
        return resolve_with_yuanbao(wechat_url, cookie_file=cookie_file)

    if mode != "auto":
        raise ValueError(f"不支持的 resolver 模式: {resolver}（可选 auto / yuanbao / greenvideo）")

    try:
        return resolve_with_yuanbao(wechat_url, cookie_file=cookie_file)
    except YuanbaoCookieMissingError:
        print("  [提示] 未配置腾讯元宝 Cookie，使用 GreenVideo 备用解析源（可用 --save-cookie 启用第一方主源）")
    except YuanbaoCookieExpiredError as e:
        print(f"  [提示] {e}，自动降级至 GreenVideo 备用解析源（建议更新元宝 Cookie）")
    except YuanbaoResolveError as e:
        print(f"  [提示] 元宝解析异常 ({e})，自动降级至 GreenVideo 备用解析源...")

    return _resolve_with_greenvideo(wechat_url)


def _find_aria2c():
    """优先使用本机魔改版 aria2c，其次查找 PATH 中的 aria2c。"""
    if CUSTOM_ARIA2C_PATH.exists():
        return str(CUSTOM_ARIA2C_PATH)
    return shutil.which("aria2c")


def _probe_remote_file(url, timeout=12):
    """通过 HEAD 探测目标文件大小与 Range 支持情况。"""
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": DEFAULT_UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            content_length = int(resp.headers.get("Content-Length", "0") or 0)
            accept_ranges = "bytes" in (resp.headers.get("Accept-Ranges", "") or "").lower()
            return content_length, accept_ranges
    except Exception:
        return 0, False


def _download_with_aria2c(url, target_path, expected_size=0, aria2c_bin=None, connections=32):
    """使用本机魔改版 aria2c 多线程下载，遇 429/503 自动降档至 16 / 8 并发。"""
    aria2c_bin = aria2c_bin or _find_aria2c()
    if not aria2c_bin:
        raise FileNotFoundError("未找到 aria2c 可执行文件")

    target = Path(target_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    control_file = Path(f"{target}.aria2")
    for stale in (target, control_file):
        if stale.exists():
            stale.unlink()

    tiers = [connections]
    for fallback_tier in (16, 8):
        if fallback_tier < connections:
            tiers.append(fallback_tier)

    last_err = ""
    t0 = time.monotonic()

    for idx, conc in enumerate(tiers):
        cmd = [
            aria2c_bin,
            "-c",
            "-x", str(conc),
            "-s", str(conc),
            "-k", "1M",
            "--file-allocation=none",
            "--retry-wait=3",
            "--max-tries=5",
            "--allow-overwrite=true",
            "--auto-file-renaming=false",
            "--summary-interval=0",
            "--console-log-level=warn",
            "--user-agent", DEFAULT_UA,
            "-d", str(target.parent),
            "-o", target.name,
            url,
        ]
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        if res.returncode == 0 and target.exists():
            final_size = target.stat().st_size
            if expected_size > 0 and final_size != expected_size:
                raise RuntimeError(f"aria2c 下载校验失败: 预期 {expected_size} 字节，实际 {final_size} 字节")
            if control_file.exists():
                control_file.unlink(missing_ok=True)
            cost = time.monotonic() - t0
            speed_mb = (final_size / (1024 * 1024)) / max(cost, 0.01)
            print(f"  aria2c 下载完成 (-x {conc}): {final_size / (1024 * 1024):.2f} MB ({cost:.2f}s, {speed_mb:.1f} MB/s)")
            return str(target)

        output = f"{res.stdout}\n{res.stderr}".strip()
        last_err = output.splitlines()[-1] if output else f"exit code {res.returncode}"
        is_throttled = any(code in output for code in ("429", "503", "Too Many Requests", "Service Unavailable"))
        is_conn_cap = "max-connection-per-server" in output or "must be between 1 and 16" in output
        if (is_throttled or is_conn_cap) and idx + 1 < len(tiers):
            reason = "超过标准版并发上限" if is_conn_cap else "触发限流"
            print(f"  [提示] aria2c (-x {conc}) {reason}，自动降档至 -x {tiers[idx + 1]} 重试...")
            continue
        break

    raise RuntimeError(f"aria2c 下载失败: {last_err}")


def _download_range_chunk(url, start_byte, end_byte, timeout=30):
    headers = {
        "User-Agent": DEFAULT_UA,
        "Range": f"bytes={start_byte}-{end_byte}",
    }
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _download_with_python_fallback(url, target_path, expected_size=0, accept_ranges=False, workers=8):
    target = Path(target_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()

    # 若服务端支持 Range 且文件 >= 4MB，则启用多线程分片并发下载
    if accept_ranges and expected_size >= 4 * 1024 * 1024:
        chunk_size = max(1024 * 1024, (expected_size + workers - 1) // workers)
        ranges = []
        pos = 0
        while pos < expected_size:
            end = min(pos + chunk_size - 1, expected_size - 1)
            ranges.append((pos, end))
            pos = end + 1

        with open(target, "wb") as out_f:
            out_f.truncate(expected_size)

        with ThreadPoolExecutor(max_workers=min(workers, len(ranges))) as pool:
            futures = [
                (start, pool.submit(_download_range_chunk, url, start, end))
                for start, end in ranges
            ]
            with open(target, "r+b") as out_f:
                for start, fut in futures:
                    data = fut.result()
                    out_f.seek(start)
                    out_f.write(data)

        final_size = target.stat().st_size
    else:
        req = urllib.request.Request(url, headers={"User-Agent": DEFAULT_UA})
        with urllib.request.urlopen(req, timeout=60) as resp, open(target, "wb") as out_f:
            while True:
                buf = resp.read(1024 * 1024)
                if not buf:
                    break
                out_f.write(buf)
        final_size = target.stat().st_size

    if expected_size > 0 and final_size != expected_size:
        raise RuntimeError(f"下载校验失败: 预期 {expected_size} 字节，实际 {final_size} 字节")

    cost = time.monotonic() - t0
    speed_mb = (final_size / (1024 * 1024)) / max(cost, 0.01)
    print(f"  Range 兜底下载完成: {final_size / (1024 * 1024):.2f} MB ({cost:.2f}s, {speed_mb:.1f} MB/s)")
    return str(target)


def download_file(url, target_path, use_aria2=True, connections=32):
    expected_size, accept_ranges = _probe_remote_file(url)
    aria2c_bin = _find_aria2c() if use_aria2 else None
    if aria2c_bin:
        try:
            return _download_with_aria2c(
                url,
                target_path,
                expected_size=expected_size,
                aria2c_bin=aria2c_bin,
                connections=connections,
            )
        except Exception as e:
            print(f"  [提示] aria2c 下载异常 ({e})，自动切换 Python 多线程 Range 兜底...")
    return _download_with_python_fallback(
        url, target_path, expected_size=expected_size, accept_ranges=accept_ranges
    )


def extract_audio(video_path, audio_path):
    Path(audio_path).parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(video_path),
        "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le",
        str(audio_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg 提取音轨失败: {res.stderr.strip()}")
    return str(audio_path)


def export_audio_cache(wav_path, mp3_path):
    """将 16kHz 单声道 WAV 压缩为轻量 MP3（48kbps）存入 scratch 目录，便于精校复听疑难片段。"""
    Path(mp3_path).parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(wav_path),
        "-c:a", "libmp3lame", "-b:a", "48k", "-ac", "1", "-ar", "16000",
        str(mp3_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg 生成音轨缓存失败: {res.stderr.strip()}")
    return str(mp3_path)


def load_whisper_model(model_path_or_name=None, device=None):
    """加载 Whisper 模型并返回 (model, device)，供单条或批量任务复用。"""
    import torch
    import whisper

    if not device:
        device = "cuda" if torch.cuda.is_available() else "cpu"

    if not model_path_or_name:
        env_model = os.environ.get("WX_WHISPER_MODEL", "").strip()
        if env_model:
            model_path_or_name = os.path.expanduser(env_model)
    if not model_path_or_name:
        for p in DEFAULT_MODEL_PATHS:
            if os.path.exists(p):
                model_path_or_name = p
                break
        if not model_path_or_name:
            model_path_or_name = "turbo"

    t0 = time.monotonic()
    print(f"  正在加载 Whisper 识别引擎: {model_path_or_name} [硬件设备: {device}]...")
    model = whisper.load_model(model_path_or_name, device=device)
    load_cost = time.monotonic() - t0
    print(f"  模型加载完成 ({load_cost:.2f}s)")
    return model, device


def transcribe_audio(
    audio_path,
    model_path_or_name=None,
    device=None,
    initial_prompt=DEFAULT_WHISPER_PROMPT,
    model=None,
):
    if model is None:
        model, device = load_whisper_model(model_path_or_name=model_path_or_name, device=device)
    elif not device:
        device = str(getattr(model, "device", "cpu"))

    print("  开始全速识别音频流...")
    t1 = time.monotonic()
    res = model.transcribe(
        str(audio_path),
        language="zh",
        initial_prompt=initial_prompt,
        condition_on_previous_text=False,
        carry_initial_prompt=True,
        fp16=(str(device).startswith("cuda")),
        verbose=False,
    )
    asr_cost = time.monotonic() - t1
    print(f"  语音识别完成 ({asr_cost:.2f}s，共 {len(res.get('segments', []))} 段)")
    return res


def _normalize_zh_punctuation(text):
    """将中文语境中的半角逗号/问号/感叹号及 Whisper 偶发残缺全角标点规范为中文标点。"""
    if not text:
        return ""
    text = re.sub(r"(?<=[\u4e00-\u9fff])[\ufffdＢ](?=[\u4e00-\u9fff])", "，", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])[\ufffdＢ]", "，", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff]),", "，", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\?", "？", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])!", "！", text)
    return text


def structure_text_to_sections(raw_text):
    """
    轻量启发式分段：按中文句末标点拆句并聚合成适合长辈阅读的自然段。
    """
    normalized = _normalize_zh_punctuation(re.sub(r"\s+", " ", (raw_text or "").strip()))
    if not normalized:
        return []
    sentences = [
        s.strip()
        for s in re.split(r"(?<=[。！？!?])", normalized)
        if s.strip()
    ]
    paragraphs = []
    current = []
    for s in sentences:
        current.append(s)
        if len("".join(current)) >= 160:
            paragraphs.append(("body", "".join(current)))
            current = []
    if current:
        paragraphs.append(("body", "".join(current)))
    return paragraphs


def render_from_json(json_path, output_dir=None, keep_extras=False):
    """
    直接从校对后的结构化 JSON 渲染最终适老排版 Word 文档（避免每次临时拼凑 Python 脚本）。
    JSON 格式:
    {
      "title": "文章标题",
      "filename": "可选自定义文件名（不含扩展名）",
      "output_path": "可选完整 .docx 路径",
      "items": [["heading", "..."], ["body", "..."], ["quote", "..."]]
    }
    """
    payload = json.loads(Path(json_path).read_text(encoding="utf-8"))
    title = (payload.get("title") or "").strip()
    if not title:
        raise ValueError("render JSON 缺少有效的 title 字段")

    raw_items = payload.get("items") or []
    items = [(str(item[0]), str(item[1])) for item in raw_items if len(item) >= 2]
    if not items:
        raise ValueError("render JSON 的 items 为空")

    if payload.get("output_path"):
        docx_path = Path(payload["output_path"])
        out_dir = docx_path.parent
        file_stem = docx_path.stem
    else:
        out_dir = Path(output_dir or DEFAULT_OUTPUT_DIR)
        file_stem = sanitize_title(payload.get("filename") or title)
        docx_path = out_dir / f"{file_stem}.docx"

    out_dir.mkdir(parents=True, exist_ok=True)
    export_docx(title, items, str(docx_path))

    result = {"title": title, "docx_path": str(docx_path)}
    if keep_extras:
        html_path = out_dir / f"{file_stem}.html"
        md_path = out_dir / f"{file_stem}.md"
        export_html(title, items, str(html_path))
        export_markdown(title, items, str(md_path))
        result["html_path"] = str(html_path)
        result["md_path"] = str(md_path)

    print(f"渲染完成: {docx_path}")
    return result


def run_pipeline(
    source_input,
    output_dir=None,
    custom_title=None,
    keep_extras=False,
    raw_out=None,
    skip_docx=False,
    use_aria2=True,
    cache_audio=None,
    whisper_model=None,
    whisper_device=None,
    model_path_or_name=None,
    resolver="auto",
    cookie_file=None,
    prefetched_info=None,
):
    total_t0 = time.monotonic()
    output_dir = Path(output_dir or DEFAULT_OUTPUT_DIR)
    output_dir.mkdir(parents=True, exist_ok=True)

    # 指定 --raw-out 时默认将轻量 MP3 音轨缓存到同目录（绝不写入输出目录）
    if cache_audio is None:
        cache_audio = bool(raw_out)

    local_mode = is_local_media_input(source_input)
    local_media_path = Path(source_input).expanduser().resolve() if local_mode else None

    if local_mode:
        vid = _safe_ascii_stem(local_media_path.stem, fallback="local_media")
        raw_title = local_media_path.stem
        title = sanitize_title(custom_title or raw_title, fallback="local_media")
        info = {
            "vid": vid,
            "rawTitle": raw_title,
            "title": title,
            "resolver": "local",
        }
        print(f"\n[1/5] 检测到本地媒体文件，跳过链接解析与下载: {local_media_path}")
    else:
        print(f"\n[1/5] 解析微信视频分享链接: {source_input}")
        t_resolve = time.monotonic()
        info = prefetched_info or resolve_video_info(source_input, resolver=resolver, cookie_file=cookie_file)
        vid = info.get("vid") or "output"
        title = sanitize_title(custom_title or info["title"], fallback=f"wechat_video_{vid}")
        used_resolver = info.get("resolver", "unknown")
        print(f"  解析成功 [{used_resolver}]: 《{title}》 (VID: {vid}, {time.monotonic() - t_resolve:.2f}s)")

    docx_path = output_dir / f"{title}.docx"
    audio_cache_path = None
    if cache_audio and raw_out:
        audio_cache_path = Path(raw_out).with_suffix(".mp3")

    def _transcribe_wav(audio_path):
        if audio_cache_path is not None:
            t_cache = time.monotonic()
            export_audio_cache(audio_path, audio_cache_path)
            cache_mb = audio_cache_path.stat().st_size / (1024 * 1024)
            print(f"  音轨复听缓存已保存: {audio_cache_path} ({cache_mb:.2f} MB, {time.monotonic() - t_cache:.2f}s)")

        print("\n[4/5] 本地硬件加速语音转写...")
        if callable(whisper_model):
            model_obj, device_obj = whisper_model()
        else:
            model_obj, device_obj = whisper_model, whisper_device
        return transcribe_audio(
            audio_path,
            model_path_or_name=model_path_or_name,
            model=model_obj,
            device=device_obj,
        )

    def _process_media(media_dir, media_stem):
        audio_path = media_dir / f"{media_stem}.wav"
        if local_mode:
            media_source = local_media_path
            print("\n[2/5] 本地文件直传模式，跳过网络下载")
        else:
            video_path = media_dir / f"{media_stem}.mp4"
            print(f"\n[2/5] 正在下载原画视频流 -> {video_path}")
            download_file(info["videoUrl"], str(video_path), use_aria2=use_aria2)
            media_source = video_path

        print(f"\n[3/5] 提取无损音频轨 -> {audio_path}")
        t_ff = time.monotonic()
        extract_audio(media_source, audio_path)
        print(f"  音轨提取完成 ({time.monotonic() - t_ff:.2f}s)")

        return _transcribe_wav(audio_path)

    if keep_extras and not local_mode:
        transcribe_result = _process_media(output_dir, title)
    else:
        # 临时目录内统一使用纯 ASCII 文件名，彻底规避路径与特殊字符编码问题
        with tempfile.TemporaryDirectory(prefix="wx_transcribe_") as tmp_dir:
            transcribe_result = _process_media(Path(tmp_dir), _safe_ascii_stem(vid))

    raw_text = _normalize_zh_punctuation((transcribe_result.get("text") or "").strip())

    meta_path = None
    if raw_out:
        raw_out_path = Path(raw_out)
        raw_out_path.parent.mkdir(parents=True, exist_ok=True)
        raw_out_path.write_text(raw_text, encoding="utf-8")
        # 同步输出带时间戳、元数据、解析源与音轨缓存路径的 sidecar JSON
        meta_path = raw_out_path.with_suffix(".meta.json")
        meta_payload = {
            "vid": vid,
            "url": str(local_media_path) if local_mode else source_input,
            "resolver": info.get("resolver", "unknown"),
            "author": info.get("author") or None,
            "title": title,
            "raw_title": info.get("rawTitle", info.get("title", "")),
            "suggested_docx_path": str(docx_path),
            "audio_cache_path": str(audio_cache_path) if audio_cache_path else None,
            "text": raw_text,
            "segments": [
                {
                    "start": round(float(seg.get("start", 0.0)), 2),
                    "end": round(float(seg.get("end", 0.0)), 2),
                    "text": (seg.get("text") or "").strip(),
                }
                for seg in transcribe_result.get("segments", [])
            ],
        }
        meta_path.write_text(json.dumps(meta_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    result = {
        "vid": vid,
        "url": str(local_media_path) if local_mode else source_input,
        "resolver": info.get("resolver", "unknown"),
        "title": title,
        "raw_text": raw_text,
    }
    if raw_out:
        result["raw_path"] = str(raw_out)
        result["meta_path"] = str(meta_path)
    if audio_cache_path:
        result["audio_cache_path"] = str(audio_cache_path)

    if not skip_docx:
        print("\n[5/5] 生成适老排版 Word 文档...")
        sections = structure_text_to_sections(raw_text)
        export_docx(title, sections, str(docx_path))
        result["docx_path"] = str(docx_path)

        if keep_extras:
            html_path = output_dir / f"{title}.html"
            md_path = output_dir / f"{title}.md"
            export_html(title, sections, str(html_path))
            export_markdown(title, sections, str(md_path))
            result["html_path"] = str(html_path)
            result["md_path"] = str(md_path)
    else:
        print(f"\n[5/5] 已跳过初稿 Word 生成 (--skip-docx)，原始转写稿已写入: {raw_out or '(仅内存返回)'}")

    total_cost = time.monotonic() - total_t0
    print(f"\n流水线执行完毕 (总耗时 {total_cost:.2f}s)！输出交付成果:")
    if "docx_path" in result:
        print(f"  - Word 文档: {result['docx_path']}")
    if raw_out:
        print(f"  - 原始文稿: {raw_out}")
    if audio_cache_path:
        print(f"  - 音轨缓存: {audio_cache_path}")
    if keep_extras and "html_path" in result:
        print(f"  - HTML 页面: {result['html_path']}")
        print(f"  - Markdown:  {result['md_path']}")

    return result


def run_batch(
    sources,
    output_dir=None,
    raw_dir=None,
    keep_extras=False,
    skip_docx=False,
    use_aria2=True,
    cache_audio=None,
    model_path_or_name=None,
    resolver="auto",
    cookie_file=None,
):
    """
    批量处理多条微信视频号链接或本地音视频文件：
    - Whisper 模型仅在首个成功下载/读取条目时惰性加载并全批复用；
    - 连续命中 GreenVideo 备用源时自动插入冷却间隔缓解限流；
    - 单条异常隔离并输出 batch_summary.json。
    """
    items = [u.strip() for u in sources if u and u.strip()]
    if not items:
        raise ValueError("未提供任何微信视频号链接或本地音视频路径")

    batch_t0 = time.monotonic()
    print(f"\n=== 批量转写模式：共 {len(items)} 项（Whisper 模型惰性加载并全批复用）===")
    model_holder = {"model": None, "device": None}

    def _get_shared_model():
        if model_holder["model"] is None:
            model_holder["model"], model_holder["device"] = load_whisper_model(
                model_path_or_name=model_path_or_name
            )
        return model_holder["model"], model_holder["device"]

    raw_dir_path = Path(raw_dir) if raw_dir else None
    if raw_dir_path:
        raw_dir_path.mkdir(parents=True, exist_ok=True)

    summary = []
    failed = 0
    prev_used_greenvideo = False

    prefetched_map = {}
    remote_urls = [s for s in items if not is_local_media_input(s)]
    if len(remote_urls) > 1 and (resolver or "auto").strip().lower() in ("auto", "yuanbao"):
        try:
            t_pre = time.monotonic()
            prefetched_map = batch_prefetch_via_ego(remote_urls, cookie_file=cookie_file)
            if prefetched_map:
                print(
                    f"  [预解析] ego-browser 元宝通道一次性解析完成 "
                    f"{len(prefetched_map)}/{len(remote_urls)} 条 ({time.monotonic() - t_pre:.2f}s)"
                )
        except Exception as e:
            print(f"  [提示] ego-browser 批量预解析未命中 ({e})，将按单条策略继续...")

    for idx, src in enumerate(items, start=1):
        print(f"\n-------------------- [{idx}/{len(items)}] --------------------")
        if prev_used_greenvideo and not is_local_media_input(src) and src not in prefetched_map:
            print(f"  [节流] 备用源冷却等待 {GREENVIDEO_BATCH_COOLDOWN_SEC:.1f}s...")
            time.sleep(GREENVIDEO_BATCH_COOLDOWN_SEC)

        raw_out = None
        if raw_dir_path:
            raw_out = str(raw_dir_path / f"v{idx}_raw.txt")
        try:
            res = run_pipeline(
                src,
                output_dir=output_dir,
                keep_extras=keep_extras,
                raw_out=raw_out,
                skip_docx=skip_docx,
                use_aria2=use_aria2,
                cache_audio=cache_audio,
                whisper_model=_get_shared_model,
                resolver=resolver,
                cookie_file=cookie_file,
                prefetched_info=prefetched_map.get(src),
            )
            prev_used_greenvideo = res.get("resolver") == "greenvideo"
            entry = {
                "index": idx,
                "status": "ok",
                "url": res.get("url", src),
                "resolver": res.get("resolver"),
                "vid": res.get("vid"),
                "title": res.get("title"),
                "raw_path": res.get("raw_path"),
                "meta_path": res.get("meta_path"),
                "audio_cache_path": res.get("audio_cache_path"),
                "docx_path": res.get("docx_path"),
            }
            summary.append(entry)
        except Exception as e:
            failed += 1
            prev_used_greenvideo = False
            print(f"\n[错误] 第 {idx} 项处理失败 ({src}): {e}", file=sys.stderr)
            summary.append({
                "index": idx,
                "status": "error",
                "url": src,
                "error": str(e),
            })

    if raw_dir_path:
        summary_path = raw_dir_path / "batch_summary.json"
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n批量清单已写入: {summary_path}")

    total_cost = time.monotonic() - batch_t0
    print(f"\n=== 批量任务结束：成功 {len(items) - failed}/{len(items)}，总耗时 {total_cost:.2f}s ===")
    return summary, failed
