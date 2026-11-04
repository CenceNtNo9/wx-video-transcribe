#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
cli.py - WeChat Video Transcriber CLI Entrypoint
"""

import sys
import argparse
from pathlib import Path

# Add src to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from pipeline import run_pipeline

def main():
    parser = argparse.ArgumentParser(
        description="微信公众号/视频号视频全自动下载、音频提取、Whisper 本地转录与适老版 Word 生成流水线"
    )
    parser.add_argument("url", help="微信视频号分享短链接 (形如 https://weixin.qq.com/sph/...)")
    parser.add_argument("-o", "--output-dir", default=r"D:\ADownload", help="成果文件输出目录 (默认: D:\\ADownload)")
    parser.add_argument("-t", "--title", default=None, help="自定义文档与视频标题 (默认使用视频原标题)")

    args = parser.parse_args()

    try:
        run_pipeline(args.url, output_dir=args.output_dir, custom_title=args.title)
    except Exception as e:
        print(f"\n[错误] 流水线执行失败: {e}", file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()
