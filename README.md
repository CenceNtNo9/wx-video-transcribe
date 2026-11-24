# wx-video-transcribe

> 微信视频号（Channels）全自动逆向解析抓取、本机 IDM 高速下载、音轨提取、本地 Whisper GPU 语音识别与适老排版 Word 文稿生成流水线。

---

## 核心特性

1. **全自动逆向解析（带 530 自动重试与 RSA 分段长加密）**：
   - 逆向实现前端加密握手协议（动态公钥拉取 + AES-128-CBC 载荷加密 + 117 字节分块 RSA PKCS#1 v1.5 长加密）；
   - 自动处理服务端密钥轮换引发的 `code: 530` 异常，刷新公钥并重试，带 20 秒请求超时与二进制 Buffer 安全拼包；
   - 自动剥离 `#话题标签`、控制字符、修饰 Emoji 与 Windows/URI 非法文件名字符。
2. **IDM 多线程下载与临时文件自动清理**：
   - 优先调用本机 IDM（`IDMan.exe`）静默多线程落盘，通过 Win32 `FindFirstChangeNotificationW` + `WaitForSingleObject` 事件驱动监控完成并校验字节数与文件锁；
   - 无 IDM 环境自动降级为 8 线程 HTTP Range 分片并发下载；
   - 默认在临时目录内使用纯 ASCII 文件名处理 `.mp4`/`.wav` 并在转写后自动清理，仅在输出目录保留最终 `.docx`。
3. **本地 GPU 硬件加速识别（内置简体中文标点引导）**：
   - 自动适配 NVIDIA CUDA（如 RTX 5080）与本地 Whisper `large-v3-turbo` 权重，内置简体中文标点 `initial_prompt`，避免输出无标点长文本；
   - 通过 `--raw-out` 同步导出纯文本与带时间戳的 `.meta.json` 方便精校。
4. **长辈专属排版优化与结构化 JSON 直出**：
   - 生成符合 OOXML Schema 规范的适老 Word (`.docx`) 文档（14pt 微软雅黑正文、1.45 倍行距、首行缩进两字符、小标题防孤行 `keep_with_next`、14.5pt 楷体金句引用）；
   - 支持 `--skip-docx` 跳过初稿写盘，再通过 `--render-json` 一键从校对后的结构化 JSON 渲染最终文档。

---

## 系统架构

```mermaid
flowchart LR
    A["微信视频号链接 (sph)"] --> B["Node.js 加密握手与解析 (resolver.js)"]
    B --> C["获取 CDN 原画 MP4 直链"]
    C --> D["本机 IDM 多线程下载 / Range 兜底"]
    D --> E["FFmpeg 提取 16kHz 单声道 WAV"]
    E --> F["本地 Whisper GPU 转录 (带中文标点 Prompt)"]
    F --> G["自动分段或校对后 JSON 渲染 (--render-json)"]
    G --> H["适老版大字 Word (.docx)"]
```

---

## 快速开始

### 1. 环境依赖

* **Node.js**: v18+（仅使用内置 `https` / `crypto`，零第三方依赖）
* **Python**: 3.10+
* **FFmpeg**: 已添加至系统环境变量 `PATH`
* **IDM**（可选，推荐）: `C:\Program Files (x86)\Internet Download Manager\IDMan.exe`

安装 Python 依赖：
```bash
pip install -r requirements.txt
```

### 2. 常用命令

一键运行（输出 `.docx` 到 `D:\ADownload` 并自动清理临时音视频）：
```bash
python cli.py "https://weixin.qq.com/sph/AdDREyjAgs" --output-dir "D:\ADownload"
```

先转写校对、再渲染最终版（推荐，避免重复写盘）：
```bash
python cli.py "https://weixin.qq.com/sph/AdDREyjAgs" --raw-out "scratch/raw.txt" --skip-docx
python cli.py --render-json "scratch/polished.json" --output-dir "D:\ADownload"
```

常用参数：
* `url`: 微信视频号分享短链接
* `-o, --output-dir`: 成果文件导出路径（默认: `D:\ADownload`）
* `-t, --title`: 自定义文件标题（默认使用清洗后的视频原标题）
* `--raw-out`: 导出原始识别文本及同目录 `.meta.json`（含时间戳分段）
* `--skip-docx`: 跳过自动初稿 `.docx` 生成
* `--render-json`: 从校对后的结构化 JSON 直接渲染最终 `.docx`
* `--keep-extras`: 保留中间 `.mp4`/`.wav` 及伴生 `.html`/`.md`
* `--no-idm`: 禁用本机 IDM，改用 Python 多线程 Range 分片下载

---

## 项目结构

```text
wx-video-transcribe/
├── cli.py                     # 统一命令行入口
├── requirements.txt           # Python 依赖清单
├── package.json               # Node 元数据
├── README.md                  # 说明文档
├── SKILL.md                   # Antigravity Skill 规范说明
└── src/
    ├── resolver.js            # Node.js 逆向加密握手与解析器（530 重试 + RSA 分段）
    ├── pipeline.py            # Python 自动化调度流水线（IDM + Whisper + JSON 渲染）
    └── docx_generator.py      # 长辈适老排版生成器（Word / HTML / Markdown）
```

---

## 开源许可

[MIT License](LICENSE)
