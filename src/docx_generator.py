# -*- coding: utf-8 -*-
"""
docx_generator.py

长辈适老版文档格式生成器
支持导出自适应大字号 Word (.docx)、独立网页 (.html) 与 Markdown (.md)
"""

import html
import os
from pathlib import Path
from docx import Document
from docx.shared import Pt, Inches, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.oxml import OxmlElement


def _set_run_font(run, font_name="微软雅黑", size_pt=14, bold=False, color_rgb=(40, 40, 40)):
    """安全设置西文与东亚字体，复用单一 <w:rFonts> 节点以符合 OOXML Schema 规范。"""
    run.font.name = font_name
    run.font.size = Pt(size_pt)
    run.bold = bold
    run.font.color.rgb = RGBColor(*color_rgb)

    rPr = run._r.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.insert(0, rFonts)
    rFonts.set(qn("w:ascii"), font_name)
    rFonts.set(qn("w:hAnsi"), font_name)
    rFonts.set(qn("w:eastAsia"), font_name)
    rFonts.set(qn("w:cs"), font_name)


def _ensure_parent_dir(output_path):
    Path(output_path).resolve().parent.mkdir(parents=True, exist_ok=True)


def export_docx(title, items, output_path):
    """
    导出针对长辈优化的 Word 文档
    items 列表元素格式: (type, text)
      - type: 'body' | 'heading' | 'quote'
    """
    _ensure_parent_dir(output_path)
    doc = Document()

    # 统一 Normal 基础样式字体，避免 Word/WPS 在空白行或标点处回退宋体
    normal_style = doc.styles["Normal"]
    normal_style.font.name = "微软雅黑"
    normal_rPr = normal_style.element.get_or_add_rPr()
    normal_rFonts = normal_rPr.find(qn("w:rFonts"))
    if normal_rFonts is None:
        normal_rFonts = OxmlElement("w:rFonts")
        normal_rPr.insert(0, normal_rFonts)
    normal_rFonts.set(qn("w:eastAsia"), "微软雅黑")

    # 页边距
    for section in doc.sections:
        section.top_margin = Inches(0.9)
        section.bottom_margin = Inches(0.9)
        section.left_margin = Inches(1.0)
        section.right_margin = Inches(1.0)

    # 标题 (22pt 醒目大字)
    p_title = doc.add_paragraph()
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_title.paragraph_format.space_before = Pt(12)
    p_title.paragraph_format.space_after = Pt(18)
    p_title.paragraph_format.keep_with_next = True
    run_title = p_title.add_run(title)
    _set_run_font(run_title, font_name="微软雅黑", size_pt=22, bold=True, color_rgb=(20, 20, 20))

    # 分割修饰线
    p_div = doc.add_paragraph()
    p_div.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_div.paragraph_format.space_after = Pt(16)
    p_div.paragraph_format.keep_with_next = True
    run_div = p_div.add_run("—" * 28)
    _set_run_font(run_div, font_name="微软雅黑", size_pt=10, bold=False, color_rgb=(180, 180, 180))

    for ptype, text in items:
        p = doc.add_paragraph()
        p.paragraph_format.line_spacing = 1.45

        if ptype == "heading":
            p.paragraph_format.space_before = Pt(16)
            p.paragraph_format.space_after = Pt(8)
            p.paragraph_format.keep_with_next = True  # 避免小标题孤行留在页尾
            run = p.add_run(text)
            _set_run_font(run, font_name="微软雅黑", size_pt=16, bold=True, color_rgb=(30, 70, 120))
        elif ptype == "quote":
            p.paragraph_format.space_before = Pt(8)
            p.paragraph_format.space_after = Pt(8)
            p.paragraph_format.left_indent = Inches(0.3)
            p.paragraph_format.right_indent = Inches(0.3)
            run = p.add_run(text)
            _set_run_font(run, font_name="楷体", size_pt=14.5, bold=False, color_rgb=(50, 50, 50))
        else:
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(10)
            p.paragraph_format.first_line_indent = Pt(28)  # 2汉字首行缩进
            run = p.add_run(text)
            _set_run_font(run, font_name="微软雅黑", size_pt=14, bold=False, color_rgb=(40, 40, 40))

    doc.save(output_path)
    return output_path


HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=2.0">
<title>{title}</title>
<style>
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
    background-color: #f7f8fa;
    color: #2c3e50;
    line-height: 1.85;
    margin: 0;
    padding: 24px 16px;
  }}
  .container {{
    max-width: 820px;
    margin: 0 auto;
    background: #ffffff;
    padding: 36px 40px;
    border-radius: 12px;
    box-shadow: 0 4px 20px rgba(0, 0, 0, 0.05);
  }}
  h1 {{
    font-size: 26px;
    color: #1a1a1a;
    text-align: center;
    line-height: 1.4;
    margin-bottom: 24px;
    padding-bottom: 16px;
    border-bottom: 2px solid #eaecef;
  }}
  h2 {{
    font-size: 20px;
    color: #1d4ed8;
    margin-top: 32px;
    margin-bottom: 14px;
    padding-left: 10px;
    border-left: 4px solid #2563eb;
  }}
  p {{
    font-size: 18px; /* 大号字体，专为长辈长久阅读优化 */
    margin-bottom: 16px;
    text-align: justify;
    text-indent: 2em;
  }}
  blockquote {{
    margin: 20px 0;
    padding: 16px 20px;
    background-color: #f8fafc;
    border-left: 4px solid #3b82f6;
    color: #334155;
    font-size: 18px;
    font-family: "Kaiti", "STKaiti", "楷体", serif;
    border-radius: 0 8px 8px 0;
  }}
  blockquote p {{
    text-indent: 0;
    margin-bottom: 8px;
  }}
  @media (max-width: 600px) {{
    .container {{ padding: 20px 16px; }}
    h1 {{ font-size: 22px; }}
    h2 {{ font-size: 19px; }}
    p, blockquote {{ font-size: 17px; }}
  }}
</style>
</head>
<body>
<div class="container">
  <h1>{title}</h1>
  {body}
</div>
</body>
</html>
"""


def export_html(title, items, output_path):
    _ensure_parent_dir(output_path)
    safe_title = html.escape(title)
    body_html = []
    for ptype, text in items:
        safe_text = html.escape(text)
        if ptype == "heading":
            body_html.append(f"<h2>{safe_text}</h2>")
        elif ptype == "quote":
            body_html.append(f"<blockquote><p>{safe_text}</p></blockquote>")
        else:
            body_html.append(f"<p>{safe_text}</p>")
    html_content = HTML_TEMPLATE.format(title=safe_title, body="\n  ".join(body_html))
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html_content)
    return output_path


def export_markdown(title, items, output_path):
    _ensure_parent_dir(output_path)
    md_lines = [f"# {title}\n"]
    for ptype, text in items:
        if ptype == "heading":
            md_lines.append(f"\n## {text}\n")
        elif ptype == "quote":
            md_lines.append(f"\n> {text}\n")
        else:
            md_lines.append(f"\n{text}\n")
    with open(output_path, "w", encoding="utf-8") as f:
        f.write("".join(md_lines))
    return output_path
