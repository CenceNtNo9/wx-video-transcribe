#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
cli.py - WeChat Video Transcriber CLI Entrypoint
"""

import argparse
import sys
from pathlib import Path

# Add src to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from pipeline import render_from_json, run_pipeline


def main():
    parser = argparse.ArgumentParser(
        description="微信公众号/视频号视频全自动下载、音频提取、Whisper 本地转录与适老版 Word 生成流水线"
    )
    parser.add_argument("url", nargs="?", default=None, help="微信视频号分享短链接 (形如 https://weixin.qq.com/sph/...)")
    parser.add_argument("-o", "--output-dir", default=r"D:\ADownload", help="成果文件输出目录 (默认: D:\\ADownload)")
    parser.add_argument("-t", "--title", default=None, help="自定义文档与视频标题 (默认使用视频原标题)")
    parser.add_argument("--keep-extras", action="store_true", help="保留中间视频/音频及伴生 HTML/Markdown 文件 (默认仅保留 .docx)")
    parser.add_argument("--raw-out", default=None, help="可选：将原始识别纯文本（及同目录 .meta.json）写入指定路径供后续校对")
    parser.add_argument("--skip-docx", action="store_true", help="仅完成转写与原始文本导出，跳过初稿 .docx 生成（适合先精校再 --render-json）")
    parser.add_argument("--no-idm", action="store_true", help="禁用本机 IDM，改用 Python 多线程分片下载")
    parser.add_argument("--render-json", default=None, help="直接从校对后的结构化 JSON 渲染最终适老排版 .docx")

    args = parser.parse_args()

    try:
        if args.render_json:
            render_from_json(
                args.render_json,
                output_dir=args.output_dir,
                keep_extras=args.keep_extras,
            )
            return

        if not args.url:
            parser.error("请提供微信视频号链接，或使用 --render-json 指定结构化文稿 JSON。")

        run_pipeline(
            args.url,
            output_dir=args.output_dir,
            custom_title=args.title,
            keep_extras=args.keep_extras,
            raw_out=args.raw_out,
            skip_docx=args.skip_docx,
            no_idm=args.no_idm,
        )
    except Exception as e:
        print(f"\n[错误] 流水线执行失败: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
