# wx-video-transcribe

> 微信视频号（Channels）全自动双源解析（腾讯元宝第一方主源 + GreenVideo 备用源）、本机魔改版 `aria2c` 高并发下载、本地音视频直传、Whisper GPU 批量语音识别与适老排版 Word 文稿生成流水线。

---

## 核心特性

1. **主备双源解析 + 本地媒体直传**：
   - **主力源（`src/yuanbao_resolver.py` + `src/yuanbao_ego_bridge.mjs`）**：接入腾讯第一方元宝接口（`yuanbao.tencent.com` + `channels.weixin.qq.com/finder-preview`）；支持本机 Cookie 文件/环境变量（`hy_user` + `hy_token`）直连，未配置 Cookie 时自动通过 `ego-browser` 已登录元宝会话零拷贝桥接（支持多链接一次开页全量预解析，全程不导出、不落盘任何 `HttpOnly` Cookie），避开免费站限流；
   - **备用源（`src/resolver.js`）**：无元宝登录态时自动降级至 GreenVideo（带 530/429/空返回指数退避重试及批量 2.5s 冷却间隔）；
   - **本地兜底**：命令行直接传入任意本地音视频文件（`.mp4`/`.mov`/`.mp3`/`.wav` 等）即跳过解析与下载，直达转写与排版。
2. **魔改版 `aria2c` 高并发下载与临时文件自动清理**：
   - 优先调用本机魔改版 `aria2c`（`C:\Users\Song\.local\bin\aria2c.exe`，默认 `-x 32 -s 32 -k 1M`），遇 `429`/`503` 自动降档至 16/8 并发并校验字节数，不可用时自动降级为 Python 8 线程 HTTP Range 分片并发下载；
   - 默认在临时目录内使用纯 ASCII 文件名处理 `.mp4`/`.wav` 并在转写后自动清理，仅在输出目录保留最终 `.docx`。
3. **本地 GPU 硬件加速与多链接批量识别**：
   - 支持命令行一次传入多个视频号链接或本地文件路径，Whisper `large-v3-turbo` CUDA 模型惰性加载并全批复用，单条异常隔离并输出 `batch_summary.json`；
   - 内置简体中文标点 `initial_prompt`，启用 `condition_on_previous_text=False` + `carry_initial_prompt=True` 抑制跨窗幻觉与乱码扩散；
   - 使用 `--raw-out` / `--raw-dir` 时同步导出纯文本、带时间戳的 `.meta.json` 以及轻量 48kbps `.mp3` 复听缓存（留在 scratch 目录，不污染 `D:\ADownload`）。
4. **长辈专属排版优化与结构化 JSON 批量直出**：
   - 生成符合 OOXML Schema 规范的适老 Word (`.docx`) 文档（14pt 微软雅黑正文、1.45 倍行距、首行缩进两字符、小标题防孤行 `keep_with_next`、14.5pt 楷体金句引用）；
   - 支持 `--skip-docx` 跳过初稿写盘，再通过 `--render-json` 一次批量渲染多个校对后的结构化 JSON。

---

## 系统架构

```mermaid
flowchart LR
    A["输入: 视频号短链 / 本地音视频"] --> B{"本地文件?"}
    B -- "是" --> E["FFmpeg 提取 16kHz WAV (+ 可选 scratch MP3 缓存)"]
    B -- "否" --> C["双源解析: 腾讯元宝主源 -> GreenVideo 备用源"]
    C --> D["魔改版 aria2c (-x 32) / Range 兜底"]
    D --> E
    E --> F["本地 Whisper GPU 惰性单次加载批量转录"]
    F --> G["自动分段或校对后 JSON 批量渲染 (--render-json)"]
    G --> H["适老版大字 Word (.docx)"]
```

---

## 快速开始

### 1. 环境依赖

* **Python**: 3.10+（元宝主源仅依赖标准库）
* **Node.js**: v18+（GreenVideo 备用源加密握手，零第三方依赖）
* **FFmpeg**: 已添加至系统环境变量 `PATH`
* **魔改版 `aria2c`**（推荐）: `C:\Users\Song\.local\bin\aria2c.exe`（或 `PATH` 中的 `aria2c`）

安装 Python 依赖：
```bash
pip install -r requirements.txt
```

### 2. 配置腾讯元宝第一方主源（可选，强烈推荐）

在浏览器登录 `https://yuanbao.tencent.com/` 后，从任意接口请求头复制包含 `hy_user` 与 `hy_token` 的 `Cookie` 字符串并保存一次：
```bash
python cli.py --save-cookie "<你的元宝 Cookie>"
```
Cookie 默认保存在 `~/.config/wx-video-transcribe/yuanbao.cookie`（也兼容环境变量 `WX_YUANBAO_COOKIE` / `SPH_YUANBAO_COOKIE` 或 `~/.config/sph-download/yuanbao.cookie`）。未配置或过期时会自动降级至 GreenVideo 备用源。

### 3. 常用命令

一键运行（支持单条/多条链接或本地文件，输出 `.docx` 到 `D:\ADownload`）：
```bash
python cli.py "https://weixin.qq.com/sph/AdDREyjAgs" --output-dir "D:\ADownload"
```

先批量转写校对、再批量渲染最终版（推荐）：
```bash
python cli.py "<URL1>" "<URL2>" "D:\videos\local.mp4" --raw-dir "scratch" --skip-docx
python cli.py --render-json "scratch/v1_polished.json" "scratch/v2_polished.json" --output-dir "D:\ADownload"
```

常用参数：
* `inputs`: 一个或多个微信视频号分享短链接或本地音视频路径
* `-o, --output-dir`: 成果文件导出路径（默认: `D:\ADownload`）
* `-t, --title`: 自定义文件标题（仅单条模式生效）
* `--resolver`: 解析策略 `auto`（默认，元宝优先+GreenVideo 兜底）/ `yuanbao` / `greenvideo`
* `--cookie-file`: 自定义元宝 Cookie 文件路径
* `--save-cookie`: 校验并保存元宝 Cookie 到本地配置文件（传 `-` 可从 stdin 读取）
* `--raw-out`: 单条模式导出原始识别文本、`.meta.json` 及同目录 `.mp3` 复听缓存
* `--raw-dir`: 批量模式导出目录（生成 `v1_raw.txt`…、`.meta.json`、`.mp3` 缓存及 `batch_summary.json`）
* `--no-audio-cache`: 导出原始文稿时不保留同目录 `.mp3` 音轨缓存
* `--skip-docx`: 跳过自动初稿 `.docx` 生成
* `--render-json`: 从一个或多个校对后的结构化 JSON 直接渲染最终 `.docx`
* `--keep-extras`: 保留中间 `.mp4`/`.wav` 及伴生 `.html`/`.md`
* `--no-aria2`: 禁用本机魔改版 `aria2c`，改用 Python 多线程 Range 分片下载

---

## 项目结构

```text
wx-video-transcribe/
├── cli.py                     # 统一命令行入口（双源/批量/本地文件/Cookie/JSON 渲染）
├── requirements.txt           # Python 依赖清单
├── package.json               # Node 元数据
├── README.md                  # 说明文档
├── SKILL.md                   # Antigravity Skill 规范说明
└── src/
    ├── yuanbao_resolver.py    # 腾讯元宝第一方视频号解析主源（纯 Python 标准库）
    ├── resolver.js            # GreenVideo 备用解析源（530/429 退避重试 + RSA 分段）
    ├── pipeline.py            # Python 自动化调度流水线（双源 + aria2c + Whisper 批处理）
    └── docx_generator.py      # 长辈适老排版生成器（Word / HTML / Markdown）
```

---

## 开源许可

[MIT License](LICENSE)
