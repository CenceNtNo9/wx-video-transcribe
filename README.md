# wx-video-transcribe

> 微信视频号（Channels）全自动逆向解析抓取、音轨提取、本地 Whisper GPU 语音识别与适老排版 Word 文稿生成流水线。

---

## 🌟 核心特性

1. **全自动逆向解析**：
   - 深入逆向分析前端加密握手协议（RSA-OAEP/PKCS1 动态密钥交换 + AES-128-CBC 载荷加密 + RSA 分段长加密）；
   - 无需人工在浏览器打开网页，输入微信视频号短链（`https://weixin.qq.com/sph/...`）即可由后台代码秒级解析获取高清原画无水印直链。
2. **极速无损处理**：
   - 原画视频直链流式多线程下载，零广告干扰；
   - 调用 FFmpeg 原生抽取 16kHz 单声道 WAV 音轨。
3. **本地 GPU 硬件加速识别**：
   - 自动适配 NVIDIA CUDA（如 RTX 5080）与本地 Whisper 权重模型（`large-v3-turbo`）；
   - 6 分钟视频仅需 ~20 秒即可完成转写，全流程离线本地运行，不消耗云端代理流量。
4. **长辈专属排版优化**：
   - 生成带 14pt 四号大字、1.45 倍行距、首行缩进两字符的优质 Word (`.docx`) 文档，适合发给长辈直接查阅；
   - 同步输出自适应移动端网页 (`.html`) 与 Markdown (`.md`) 格式。

---

## 🛠️ 系统架构

```mermaid
flowchart LR
    A["微信视频号链接 (sph)"] --> B["Node.js 密钥交换与逆向解析 (resolver.js)"]
    B --> C["获取 CDN 原画 MP4 视频直链"]
    C --> D["流式高速下载"]
    D --> E["FFmpeg 提取 16kHz 音轨"]
    E --> F["本地 Whisper GPU 硬件加速转录"]
    F --> G["智能断句与错词校对"]
    G --> H1["适老版大字 Word (.docx)"]
    G --> H2["自适应移动端网页 (.html)"]
    G --> H3["纯净 Markdown (.md)"]
```

---

## 🚀 快速开始

### 1. 环境依赖

* **Node.js**: v18+ (使用内置 `crypto` 模块，无需额外依赖)
* **Python**: 3.10+
* **FFmpeg**: 已添加至系统环境变量 PATH

安装 Python 依赖：
```bash
pip install -r requirements.txt
```

### 2. 一键运行

```bash
python cli.py "https://weixin.qq.com/sph/AjRiIU7xao" --output-dir "D:\ADownload"
```

参数说明：
* `url`: 微信视频号分享短链接
* `-o, --output-dir`: 成果文件导出路径（默认: `D:\ADownload`）
* `-t, --title`: 自定义文件标题（可选，默认使用视频号原生标题）

---

## 📂 项目结构

```text
wx-video-transcribe/
├── cli.py                     # 统一命令行入口
├── requirements.txt           # Python 依赖清单
├── package.json               # Node 元数据
├── README.md                  # 说明文档
├── SKILL.md                   # Antigravity Skill 规范说明
└── src/
    ├── resolver.js            # Node.js 逆向加密握手与解析器
    ├── pipeline.py            # Python 自动化调度流水线
    └── docx_generator.py      # 长辈适老排版生成器
```

---

## 📄 开源许可

[MIT License](LICENSE)
