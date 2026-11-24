# -*- coding: utf-8 -*-
"""
pipeline.py

端到端全自动流水线
1. 调用 resolver.js 逆向获取视频直链（支持 530 密钥轮换自动重试与 RSA 分段加密）
2. 优先调用本机 IDM 多线程高速下载原画视频（Win32 目录事件驱动等待 + 多线程 Range 兜底）
3. FFmpeg 抽离 16kHz 单声道音轨
4. Whisper GPU 硬件加速转录（内置简体中文标点引导 prompt）
5. 生成适老排版 Word (.docx)，可选输出 HTML 与 Markdown，支持从校对后 JSON 一键渲染
"""

import ctypes
import json
import os
import re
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
except ImportError:
    from docx_generator import export_docx, export_html, export_markdown

DEFAULT_MODEL_PATHS = [
    r"D:\Models\whisper\large-v3-turbo.pt",
    os.path.expanduser(r"~/.cache/whisper/large-v3-turbo.pt"),
]

IDM_EXE_PATH = Path(r"C:\Program Files (x86)\Internet Download Manager\IDMan.exe")
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
DEFAULT_WHISPER_PROMPT = "以下是普通话的句子，请使用简体中文，并加上规范的中文标点符号。"

# Win32 directory change notification constants for event-driven file arrival waiting
_FILE_NOTIFY_CHANGE_FILE_NAME = 0x00000001
_FILE_NOTIFY_CHANGE_SIZE = 0x00000008
_FILE_NOTIFY_CHANGE_LAST_WRITE = 0x00000010
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_WAIT_OBJECT_0 = 0x00000000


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


def resolve_video_info(wechat_url):
    resolver_js = CURRENT_DIR / "resolver.js"
    cmd = ["node", str(resolver_js), wechat_url]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=90)
    if res.returncode != 0:
        raise RuntimeError(f"解析视频失败: {res.stderr.strip() or res.stdout.strip()}")
    return json.loads(res.stdout.strip())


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


def _is_file_unlocked(path):
    """检查文件是否已释放独占写锁（确认 IDM 已完成落盘合并）。"""
    try:
        with open(path, "r+b"):
            return True
    except OSError:
        return False


def _wait_for_file_ready_win32(target_path, expected_size=0, startup_timeout=25.0, total_timeout=180.0):
    """
    基于 Win32 FindFirstChangeNotificationW + WaitForSingleObject 的事件驱动落盘等待，
    避免高频忙轮询，同时在大小匹配且无写入锁后立即返回。
    """
    target = Path(target_path)
    parent = str(target.parent)
    kernel32 = ctypes.windll.kernel32
    kernel32.FindFirstChangeNotificationW.argtypes = [ctypes.c_wchar_p, ctypes.c_bool, ctypes.c_uint32]
    kernel32.FindFirstChangeNotificationW.restype = ctypes.c_void_p
    kernel32.FindNextChangeNotification.argtypes = [ctypes.c_void_p]
    kernel32.FindNextChangeNotification.restype = ctypes.c_bool
    kernel32.FindCloseChangeNotification.argtypes = [ctypes.c_void_p]
    kernel32.FindCloseChangeNotification.restype = ctypes.c_bool
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel32.WaitForSingleObject.restype = ctypes.c_uint32

    flags = _FILE_NOTIFY_CHANGE_FILE_NAME | _FILE_NOTIFY_CHANGE_SIZE | _FILE_NOTIFY_CHANGE_LAST_WRITE
    handle = kernel32.FindFirstChangeNotificationW(parent, False, flags)

    start_ts = time.monotonic()
    last_size = -1
    stable_since = None

    try:
        while True:
            now = time.monotonic()
            elapsed = now - start_ts

            if target.exists():
                try:
                    cur_size = target.stat().st_size
                except OSError:
                    cur_size = 0

                if expected_size > 0:
                    if cur_size >= expected_size and _is_file_unlocked(target):
                        return cur_size
                elif cur_size > 0:
                    if cur_size == last_size and _is_file_unlocked(target):
                        if stable_since is None:
                            stable_since = now
                        elif now - stable_since >= 1.0:
                            return cur_size
                    else:
                        last_size = cur_size
                        stable_since = None
            elif elapsed > startup_timeout:
                raise TimeoutError(f"IDM 在 {startup_timeout:.0f}s 内未开始落盘目标文件")

            if elapsed > total_timeout:
                raise TimeoutError(f"IDM 下载超过总超时限制 ({total_timeout:.0f}s)")

            if handle and handle != _INVALID_HANDLE_VALUE:
                wait_res = kernel32.WaitForSingleObject(handle, 500)
                if wait_res == _WAIT_OBJECT_0:
                    kernel32.FindNextChangeNotification(handle)
            else:
                time.sleep(0.3)
    finally:
        if handle and handle != _INVALID_HANDLE_VALUE:
            kernel32.FindCloseChangeNotification(handle)


def _download_with_idm(url, target_path, expected_size=0):
    target = Path(target_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    # 先移除同名旧文件，防止 IDM 弹出覆盖确认对话框阻塞流水线
    if target.exists():
        target.unlink()

    t0 = time.monotonic()
    cmd = [
        str(IDM_EXE_PATH),
        "/d", url,
        "/p", str(target.parent),
        "/f", target.name,
        "/n",
    ]
    # 使用非阻塞 Popen 投递：若 IDM 未在后台运行，拉起的是驻留 GUI 进程，不可同步等待退出
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    final_size = _wait_for_file_ready_win32(target, expected_size=expected_size, startup_timeout=10.0)
    cost = time.monotonic() - t0
    speed_mb = (final_size / (1024 * 1024)) / max(cost, 0.01)
    print(f"  IDM 下载完成: {final_size / (1024 * 1024):.2f} MB ({cost:.2f}s, {speed_mb:.1f} MB/s)")
    return str(target)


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
    print(f"  下载完成: {final_size / (1024 * 1024):.2f} MB ({cost:.2f}s, {speed_mb:.1f} MB/s)")
    return str(target)


def download_file(url, target_path, use_idm=True):
    expected_size, accept_ranges = _probe_remote_file(url)
    if use_idm and os.name == "nt" and IDM_EXE_PATH.exists():
        try:
            return _download_with_idm(url, target_path, expected_size=expected_size)
        except Exception as e:
            print(f"  [提示] IDM 下载未能按期落盘 ({e})，自动切换多线程分片下载兜底...")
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


def transcribe_audio(audio_path, model_path_or_name=None, device=None, initial_prompt=DEFAULT_WHISPER_PROMPT):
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

    t0 = time.monotonic()
    print(f"  正在加载 Whisper 识别引擎: {model_path_or_name} [硬件设备: {device}]...")
    model = whisper.load_model(model_path_or_name, device=device)
    load_cost = time.monotonic() - t0
    print(f"  模型加载完成 ({load_cost:.2f}s)，开始全速识别音频流...")

    t1 = time.monotonic()
    res = model.transcribe(
        str(audio_path),
        language="zh",
        initial_prompt=initial_prompt,
        fp16=(device == "cuda"),
        verbose=False,
    )
    asr_cost = time.monotonic() - t1
    print(f"  语音识别完成 ({asr_cost:.2f}s，共 {len(res.get('segments', []))} 段)")
    return res


def _normalize_zh_punctuation(text):
    """将中文语境中的半角逗号/问号/感叹号规范为全角中文标点。"""
    if not text:
        return ""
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
        out_dir = Path(output_dir or r"D:\ADownload")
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
    wechat_url,
    output_dir=r"D:\ADownload",
    custom_title=None,
    keep_extras=False,
    raw_out=None,
    skip_docx=False,
    no_idm=False,
):
    total_t0 = time.monotonic()
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n[1/5] 解析微信视频分享链接: {wechat_url}")
    t_resolve = time.monotonic()
    info = resolve_video_info(wechat_url)
    vid = info.get("vid") or "output"
    title = sanitize_title(custom_title or info["title"], fallback=f"wechat_video_{vid}")
    print(f"  解析成功: 《{title}》 (VID: {vid}, {time.monotonic() - t_resolve:.2f}s)")

    docx_path = output_dir / f"{title}.docx"

    def _process_media(media_dir, media_stem):
        video_path = media_dir / f"{media_stem}.mp4"
        audio_path = media_dir / f"{media_stem}.wav"

        print(f"\n[2/5] 正在下载原画视频流 -> {video_path}")
        download_file(info["videoUrl"], str(video_path), use_idm=(not no_idm))

        print(f"\n[3/5] 提取无损音频轨 -> {audio_path}")
        t_ff = time.monotonic()
        extract_audio(video_path, audio_path)
        print(f"  音轨提取完成 ({time.monotonic() - t_ff:.2f}s)")

        print(f"\n[4/5] 本地硬件加速语音转写...")
        return transcribe_audio(audio_path)

    if keep_extras:
        transcribe_result = _process_media(output_dir, title)
    else:
        # 临时目录内统一使用纯 ASCII 文件名，彻底规避 IDM/FFmpeg 特殊字符编码问题
        with tempfile.TemporaryDirectory(prefix="wx_transcribe_") as tmp_dir:
            transcribe_result = _process_media(Path(tmp_dir), _safe_ascii_stem(vid))

    raw_text = _normalize_zh_punctuation((transcribe_result.get("text") or "").strip())

    if raw_out:
        raw_out_path = Path(raw_out)
        raw_out_path.parent.mkdir(parents=True, exist_ok=True)
        raw_out_path.write_text(raw_text, encoding="utf-8")
        # 同步输出带时间戳与元数据的 sidecar JSON，方便后续人工校对与渲染
        meta_path = raw_out_path.with_suffix(".meta.json")
        meta_payload = {
            "vid": vid,
            "url": wechat_url,
            "title": title,
            "raw_title": info.get("rawTitle", info.get("title", "")),
            "suggested_docx_path": str(docx_path),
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
        "title": title,
        "raw_text": raw_text,
    }

    if not skip_docx:
        print(f"\n[5/5] 生成适老排版 Word 文档...")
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
    if keep_extras and "html_path" in result:
        print(f"  - HTML 页面: {result['html_path']}")
        print(f"  - Markdown:  {result['md_path']}")

    return result
