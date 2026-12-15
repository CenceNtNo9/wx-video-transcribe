# -*- coding: utf-8 -*-
"""
yuanbao_resolver.py

基于腾讯第一方接口（元宝网页端 + channels.weixin.qq.com 预览接口）的微信视频号解析器。
支持两种免限流鉴权通道（按优先级自动切换）：
  1. 本机 Cookie 文件 / 环境变量（含 hy_user 与 hy_token，纯 Python HTTP，最快）；
  2. ego-browser 已登录会话零拷贝桥接（在元宝页面内 page.fetch 原生复用 HttpOnly Cookie，
     不读取、不导出、不落盘任何 Cookie 明文）。
"""

import html
import json
import os
import random
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PREVIEW_HOST = "https://channels.weixin.qq.com"
PREVIEW_FEED_API = f"{PREVIEW_HOST}/finder-preview/api/feed/get_feed_info"
YUANBAO_HOST = "https://yuanbao.tencent.com"
YUANBAO_PARSE_API = f"{YUANBAO_HOST}/api/weixin/get_parse_result"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
HTTP_TIMEOUT = 20

CURRENT_DIR = Path(__file__).resolve().parent
EGO_BRIDGE_MJS = CURRENT_DIR / "yuanbao_ego_bridge.mjs"

ENV_COOKIE_VALUES = ("WX_YUANBAO_COOKIE", "SPH_YUANBAO_COOKIE")
ENV_COOKIE_FILES = ("WX_COOKIE_FILE", "SPH_COOKIE_FILE")
REQUIRED_COOKIE_FIELDS = ("hy_user", "hy_token")
_AUTH_ERROR_CODES = {"20000", "401", "1001", "20036"}


class YuanbaoResolveError(RuntimeError):
    """元宝解析失败基类。"""


class YuanbaoCookieMissingError(YuanbaoResolveError):
    """未配置元宝 Cookie，且 ego-browser 不可用或未登录。"""


class YuanbaoCookieExpiredError(YuanbaoResolveError):
    """元宝登录态缺字段或已失效。"""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def default_cookie_path() -> Path:
    return Path.home() / ".config" / "wx-video-transcribe" / "yuanbao.cookie"


def _candidate_cookie_paths(cli_cookie_file=None) -> list[Path]:
    paths = []
    if cli_cookie_file:
        paths.append(Path(cli_cookie_file).expanduser())
    for env_name in ENV_COOKIE_FILES:
        val = os.environ.get(env_name, "").strip()
        if val:
            paths.append(Path(val).expanduser())
    paths.append(default_cookie_path())
    # 兼容 sph-download 社区约定路径
    paths.append(Path.home() / ".config" / "sph-download" / "yuanbao.cookie")
    return paths


def parse_cookie(cookie_str: str) -> dict:
    out = {}
    for item in (cookie_str or "").split(";"):
        item = item.strip()
        if "=" in item:
            k, v = item.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def missing_cookie_fields(cookie_str: str) -> list[str]:
    cmap = parse_cookie(cookie_str)
    return [k for k in REQUIRED_COOKIE_FIELDS if not cmap.get(k)]


def load_cookie(cli_cookie_file=None) -> tuple[str | None, str]:
    """返回 (cookie_str 或 None, 来源描述)。来源描述不含任何 Cookie 明文。"""
    if not cli_cookie_file:
        for env_name in ENV_COOKIE_VALUES:
            val = os.environ.get(env_name, "").strip()
            if val:
                return val, f"环境变量 {env_name}"

    for path in _candidate_cookie_paths(cli_cookie_file):
        if path.is_file():
            val = path.read_text(encoding="utf-8").strip()
            if val:
                return val, str(path)

    return None, str(default_cookie_path())


def save_cookie(cookie_str: str, target_path=None) -> Path:
    """校验必要字段后保存元宝 Cookie 到本机配置文件（不打印明文）。"""
    cleaned = (cookie_str or "").strip()
    if cleaned.lower().startswith("cookie:"):
        cleaned = cleaned.split(":", 1)[1].strip()
    lacking = missing_cookie_fields(cleaned)
    if lacking:
        raise YuanbaoCookieExpiredError(
            f"Cookie 缺少必需字段: {'、'.join(lacking)}（请在 yuanbao.tencent.com 登录后复制完整 Cookie）"
        )
    dest = Path(target_path).expanduser() if target_path else default_cookie_path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(cleaned + "\n", encoding="utf-8")
    try:
        os.chmod(dest, 0o600)
    except OSError:
        pass
    return dest


def parse_share_id(text: str) -> str:
    """从分享短链、预览页链接、带链接分享文案或裸短码提取视频号短码。"""
    text = (text or "").strip()
    m = (
        re.search(r"weixin\.qq\.com/sph/([A-Za-z0-9_-]+)", text)
        or re.search(r"channels\.weixin\.qq\.com/finder-preview/pages/sph\?[^#\s]*?\bid=([A-Za-z0-9_-]+)", text)
        or re.search(r"[?&]id=([A-Za-z0-9_-]+)", text)
    )
    if m:
        return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9_-]{6,32}", text):
        return text

    url_match = re.search(r"https?://[^\s]+", text)
    if url_match:
        try:
            opener = urllib.request.build_opener(_NoRedirect)
            opener.open(
                urllib.request.Request(url_match.group(0), headers={"User-Agent": USER_AGENT}),
                timeout=HTTP_TIMEOUT,
            )
        except urllib.error.HTTPError as e:
            loc = e.headers.get("Location") or ""
            m2 = re.search(r"(?:/sph/|[?&]id=)([A-Za-z0-9_-]+)", loc)
            if m2:
                return m2.group(1)
        except (urllib.error.URLError, OSError):
            pass

    raise YuanbaoResolveError(f"无法从输入中识别微信视频号短码: {text!r}")


def _strip_html(text) -> str:
    if not text:
        return ""
    cleaned = re.sub(r"<br\s*/?>", " ", str(text), flags=re.I)
    cleaned = re.sub(r"<[^>]+>", "", cleaned)
    return re.sub(r"\s+", " ", html.unescape(cleaned)).strip()


def _post_json(url: str, payload: dict, headers: dict) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
        return json.load(resp)


def fetch_public_feed(short_id: str) -> dict:
    """匿名拉取视频号公开预览元数据（标题文案、作者、封面）。"""
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/plain, */*",
        "User-Agent": USER_AGENT,
        "Origin": PREVIEW_HOST,
        "Referer": f"{PREVIEW_HOST}/finder-preview/pages/sph?id={short_id}",
    }
    return _post_json(PREVIEW_FEED_API, {"baseReq": {"generalToken": ""}, "shortUri": short_id}, headers)


def _extract_video_url(feed_info: dict) -> str | None:
    for field in ("h264VideoInfo", "h265VideoInfo"):
        url = (feed_info.get(field) or {}).get("videoUrl")
        if url:
            return url
    return feed_info.get("videoUrl") or None


def _extract_token_and_eid(playable_url: str, wx_export_id: str) -> tuple[str, str]:
    export_id = wx_export_id or ""
    token = ""
    if playable_url:
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(playable_url).query)
        token = (qs.get("token") or [""])[0]
        export_id = (qs.get("eid") or [export_id])[0]
    return token, export_id


def _exchange_token_for_video_url(token: str, export_id: str) -> tuple[str, dict]:
    """用临时 token + exportId 向微信预览接口换取原画 MP4 直链。"""
    rid = f"{int(time.time()):x}-" + "".join(random.choice("0123456789abcdef") for _ in range(8))
    page = f"{PREVIEW_HOST}/finder-preview/pages/feed"
    api_url = f"{PREVIEW_FEED_API}?_rid={rid}&_pageUrl={urllib.parse.quote(page, safe=':')}"
    referer = (
        f"{page}?entry_card_type=48&comment_scene=39&appid=0"
        f"&token={urllib.parse.quote(token, safe='')}"
        f"&entry_scene=0&eid={urllib.parse.quote(export_id, safe='')}"
    )

    try:
        feed_resp = _post_json(
            api_url,
            {"baseReq": {"generalToken": token}, "exportId": export_id},
            {
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Content-Type": "application/json",
                "Origin": PREVIEW_HOST,
                "Referer": referer,
                "User-Agent": USER_AGENT,
            },
        )
    except (urllib.error.URLError, OSError) as e:
        raise YuanbaoResolveError(f"微信预览接口网络异常: {e}") from None

    if feed_resp.get("errCode") != 0:
        raise YuanbaoResolveError(
            f"微信预览接口返回错误: errCode={feed_resp.get('errCode')} {feed_resp.get('errMsg')}"
        )

    data2 = feed_resp.get("data") or {}
    err2 = data2.get("errMsg") or {}
    if err2.get("type") or _strip_html(err2.get("title")):
        raise YuanbaoResolveError(
            f"视频不可播放: {_strip_html(err2.get('title'))} {_strip_html(err2.get('content'))}".strip()
        )

    feed_info = data2.get("feedInfo") or {}
    video_url = _extract_video_url(feed_info)
    if not video_url:
        raise YuanbaoResolveError("元宝解析成功但未返回视频流地址（可能为纯图文动态）")

    return video_url, feed_info


def _fetch_parse_result_with_cookie(share_url: str, cookie: str) -> tuple[str, str]:
    """用本机元宝 Cookie 直接请求 /api/weixin/get_parse_result，返回 (token, export_id)。"""
    lacking = missing_cookie_fields(cookie)
    if lacking:
        raise YuanbaoCookieExpiredError(f"元宝 Cookie 缺少必需字段 {'、'.join(lacking)}")

    cmap = parse_cookie(cookie)
    headers = {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Content-Type": "application/json",
        "Origin": YUANBAO_HOST,
        "Referer": f"{YUANBAO_HOST}/",
        "User-Agent": USER_AGENT,
        "X-Requested-With": "XMLHttpRequest",
        "X-Source": "web",
        "X-Platform": "win",
        "X-Language": "zh-CN",
        "X-Id": cmap["hy_user"],
        "T-Userid": cmap["hy_user"],
        "Cookie": cookie.strip(),
    }

    try:
        parsed = _post_json(
            YUANBAO_PARSE_API,
            {"type": "video_channel_url", "url": share_url, "scene": 1},
            headers,
        )
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise YuanbaoCookieExpiredError(f"元宝登录态已失效或过期 (HTTP {e.code})") from None
        raise YuanbaoResolveError(f"元宝解析接口请求失败 (HTTP {e.code})") from None
    except (urllib.error.URLError, OSError) as e:
        raise YuanbaoResolveError(f"元宝解析接口网络异常: {e}") from None

    err_obj = parsed.get("error") or {}
    err_code = str(err_obj.get("code") or parsed.get("code") or "")
    if err_code in _AUTH_ERROR_CODES:
        raise YuanbaoCookieExpiredError(f"元宝登录态已失效或过期 (错误码 {err_code})")

    data = parsed.get("data") or {}
    token, export_id = _extract_token_and_eid(data.get("playable_url") or "", data.get("wx_export_id") or "")
    if not export_id or not token:
        raise YuanbaoResolveError(
            f"元宝未返回临时访问凭据 (code={parsed.get('code')}, msg={parsed.get('msg')})"
        )
    return token, export_id


def _find_ego_browser() -> str | None:
    return shutil.which("ego-browser")


def _fetch_parse_results_via_ego(share_urls: list[str]) -> dict[str, tuple[str, str]]:
    """
    通过本机 ego-browser 已登录的腾讯元宝页面批量换取 (token, export_id)。
    不读取、不导出任何 Cookie，全程页内原生 fetch。
    """
    ego_bin = _find_ego_browser()
    if not ego_bin or not EGO_BRIDGE_MJS.is_file():
        raise YuanbaoCookieMissingError("未检测到 ego-browser 或桥接脚本")

    with tempfile.TemporaryDirectory(prefix="wx_ego_yb_") as tmp:
        tmp_dir = Path(tmp)
        job_path = tmp_dir / "job.json"
        out_path = tmp_dir / "out.json"
        entry_path = tmp_dir / "run.mjs"

        job_path.write_text(json.dumps({"urls": share_urls}, ensure_ascii=False), encoding="utf-8")
        bridge_uri = EGO_BRIDGE_MJS.resolve().as_uri()
        entry_code = (
            f"import {{ runFromJobFile }} from {json.dumps(bridge_uri)};\n"
            f"await runFromJobFile({json.dumps(job_path.resolve().as_posix())}, "
            f"{json.dumps(out_path.resolve().as_posix())});\n"
        )
        entry_path.write_text(entry_code, encoding="utf-8")

        cmd = [ego_bin, "nodejs", "-e", f"await import('{entry_path.resolve().as_uri()}')"]
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        if res.returncode != 0 or not out_path.is_file():
            err_msg = (res.stderr or res.stdout or "").strip().splitlines()[-1:] or ["unknown error"]
            raise YuanbaoResolveError(f"ego-browser 元宝桥接执行失败: {err_msg[0]}")

        payload = json.loads(out_path.read_text(encoding="utf-8"))
        if not payload.get("ok"):
            if payload.get("errorCode") == "NOT_LOGGED_IN":
                raise YuanbaoCookieExpiredError(payload.get("error") or "ego-browser 中元宝未登录")
            raise YuanbaoResolveError(payload.get("error") or "ego-browser 元宝桥接返回异常")

        out_map = {}
        for item in payload.get("results") or []:
            u = item.get("url")
            status = item.get("status")
            err_code = str(item.get("code") or "")
            if status in (401, 403) or err_code in _AUTH_ERROR_CODES:
                raise YuanbaoCookieExpiredError(f"ego-browser 元宝登录态已失效 (status={status}, code={err_code})")
            token, export_id = _extract_token_and_eid(
                item.get("playable_url") or "",
                item.get("wx_export_id") or "",
            )
            if not token or not export_id:
                raise YuanbaoResolveError(
                    f"元宝未返回临时访问凭据 (url={u}, code={item.get('code')}, msg={item.get('msg')})"
                )
            out_map[u] = (token, export_id)
        return out_map


def _build_resolved_info(short_id: str, token: str, export_id: str, channel_tag: str) -> dict:
    raw_title = ""
    author = ""
    cover_url = None
    try:
        pub = fetch_public_feed(short_id)
        if pub.get("errCode") == 0:
            pdata = pub.get("data") or {}
            pfeed = pdata.get("feedInfo") or {}
            raw_title = (pfeed.get("description") or "").strip()
            author = ((pdata.get("authorInfo") or {}).get("nickname") or "").strip()
            cover_url = pfeed.get("coverUrl") or None
    except Exception:
        pass

    video_url, feed_info = _exchange_token_for_video_url(token, export_id)
    if not raw_title:
        raw_title = (feed_info.get("description") or "").strip()
    if not cover_url:
        cover_url = feed_info.get("coverUrl") or None

    return {
        "vid": short_id,
        "rawTitle": raw_title,
        "title": raw_title or f"wechat_video_{short_id}",
        "videoUrl": video_url,
        "coverUrl": cover_url,
        "author": author,
        "resolver": channel_tag,
    }


def resolve_with_yuanbao(wechat_url: str, cookie_file=None, allow_ego=True) -> dict:
    """
    使用元宝第一方接口解析单条视频号链接：
    1. 若配置了本地 Cookie 文件/环境变量，走纯 Python HTTP；
    2. 否则（或 cookie_file 未指定且启用 allow_ego 时）自动走 ego-browser 已登录会话零拷贝桥接。
    """
    short_id = parse_share_id(wechat_url)
    share_url = f"https://weixin.qq.com/sph/{short_id}"

    cookie, source = load_cookie(cookie_file)
    if cookie:
        token, export_id = _fetch_parse_result_with_cookie(share_url, cookie)
        return _build_resolved_info(short_id, token, export_id, channel_tag="yuanbao-cookie")

    if allow_ego and not cookie_file:
        ego_map = _fetch_parse_results_via_ego([share_url])
        token, export_id = ego_map[share_url]
        return _build_resolved_info(short_id, token, export_id, channel_tag="yuanbao-ego")

    raise YuanbaoCookieMissingError(f"未找到元宝 Cookie（默认路径: {source}）")


def batch_prefetch_via_ego(wechat_urls: list[str], cookie_file=None) -> dict[str, dict]:
    """
    批量预解析优化：当未配置本地 Cookie 文件且存在多条远程视频号链接时，
    单次连接 ego-browser 一次性换取全部链接的临时凭据并构造解析结果映射 {原输入: info}。
    失败或未登录时返回空字典，交由单条逻辑正常降级。
    """
    if cookie_file:
        return {}
    cookie, _ = load_cookie(None)
    if cookie or not wechat_urls:
        return {}

    pairs = []
    for raw_url in wechat_urls:
        try:
            sid = parse_share_id(raw_url)
            pairs.append((raw_url, sid, f"https://weixin.qq.com/sph/{sid}"))
        except Exception:
            continue
    if not pairs:
        return {}

    share_urls = list(dict.fromkeys(p[2] for p in pairs))
    ego_map = _fetch_parse_results_via_ego(share_urls)
    resolved = {}
    for raw_url, sid, share_url in pairs:
        if share_url in ego_map:
            tok, eid = ego_map[share_url]
            try:
                resolved[raw_url] = _build_resolved_info(sid, tok, eid, channel_tag="yuanbao-ego")
            except Exception:
                pass
    return resolved
