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

from pipeline import (
    DEFAULT_OUTPUT_DIR,
    default_cookie_path,
    render_from_json,
    run_batch,
    run_pipeline,
    save_cookie,
)


def main():
    parser = argparse.ArgumentParser(
        description="微信公众号/视频号视频全自动解析（元宝主源 + GreenVideo 备用）、aria2c 下载、Whisper GPU 转录与适老版 Word 生成流水线"
    )
    parser.add_argument(
        "inputs",
        nargs="*",
        help="一个或多个微信视频号分享短链接 (https://weixin.qq.com/sph/...) 或本地音视频文件路径",
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        default=DEFAULT_OUTPUT_DIR,
        help="成果文件输出目录 (默认读取环境变量 WX_OUTPUT_DIR，否则为 ./output)",
    )
    parser.add_argument("-t", "--title", default=None, help="自定义文档与视频标题（仅单条输入时生效）")
    parser.add_argument(
        "-m",
        "--model",
        default=None,
        help="Whisper 模型名称或本地 .pt 权重路径 (默认读取 WX_WHISPER_MODEL，否则使用 turbo)",
    )
    parser.add_argument(
        "--resolver",
        choices=("auto", "yuanbao", "greenvideo"),
        default="auto",
        help="视频号解析策略: auto (元宝优先+GreenVideo兜底, 默认) / yuanbao / greenvideo",
    )
    parser.add_argument(
        "--cookie-file",
        default=None,
        help=f"腾讯元宝 Cookie 文件路径 (默认自动查找 {default_cookie_path()})",
    )
    parser.add_argument(
        "--save-cookie",
        default=None,
        help="校验并保存腾讯元宝 Cookie 字符串到本地配置文件（不回显内容）",
    )
    parser.add_argument("--keep-extras", action="store_true", help="保留中间视频/音频及伴生 HTML/Markdown 文件 (默认仅保留 .docx)")
    parser.add_argument("--raw-out", default=None, help="单条模式：导出原始识别纯文本、.meta.json 及同目录轻量 MP3 音轨缓存")
    parser.add_argument("--raw-dir", default=None, help="批量模式：将各条原始文稿 (v1_raw.txt...)、.meta.json、.mp3 缓存及 batch_summary.json 写入指定目录")
    parser.add_argument("--no-audio-cache", action="store_true", help="导出原始文稿时不保留同目录轻量 MP3 音轨缓存")
    parser.add_argument("--skip-docx", action="store_true", help="仅完成转写与原始文本导出，跳过初稿 .docx 生成（适合先精校再 --render-json）")
    parser.add_argument("--no-aria2", action="store_true", help="禁用本机魔改版 aria2c，改用 Python 多线程 Range 分片下载")
    parser.add_argument(
        "--render-json",
        nargs="+",
        default=None,
        help="直接从一个或多个校对后的结构化 JSON 渲染最终适老排版 .docx",
    )

    args = parser.parse_args()

    try:
        if args.save_cookie is not None:
            cookie_val = args.save_cookie
            if cookie_val == "-":
                cookie_val = sys.stdin.read()
            saved = save_cookie(cookie_val, target_path=args.cookie_file)
            print(f"腾讯元宝 Cookie 校验通过并已安全保存至: {saved}")
            if not args.inputs and not args.render_json:
                return

        if args.render_json:
            for jp in args.render_json:
                render_from_json(
                    jp,
                    output_dir=args.output_dir,
                    keep_extras=args.keep_extras,
                )
            return

        if not args.inputs:
            parser.error("请提供至少一个微信视频号链接或本地音视频路径，或使用 --render-json / --save-cookie。")

        cache_audio = False if args.no_audio_cache else None

        if len(args.inputs) > 1 or args.raw_dir:
            raw_dir = args.raw_dir
            if not raw_dir and args.raw_out:
                raw_dir = str(Path(args.raw_out).parent)
            _, failed = run_batch(
                args.inputs,
                output_dir=args.output_dir,
                raw_dir=raw_dir,
                keep_extras=args.keep_extras,
                skip_docx=args.skip_docx,
                use_aria2=(not args.no_aria2),
                cache_audio=cache_audio,
                model_path_or_name=args.model,
                resolver=args.resolver,
                cookie_file=args.cookie_file,
            )
            if failed > 0:
                sys.exit(1)
            return

        run_pipeline(
            args.inputs[0],
            output_dir=args.output_dir,
            custom_title=args.title,
            keep_extras=args.keep_extras,
            raw_out=args.raw_out,
            skip_docx=args.skip_docx,
            use_aria2=(not args.no_aria2),
            cache_audio=cache_audio,
            model_path_or_name=args.model,
            resolver=args.resolver,
            cookie_file=args.cookie_file,
        )
    except Exception as e:
        print(f"\n[错误] 流水线执行失败: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
