"""Template-based whiteboard, mind maps and speaker crop previews."""

import math
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

BACKGROUND = "#F8F7F2"
TEXT = "#24394A"
MUTED = "#536875"
BLUE = "#216A83"
GREEN = "#E6F0ED"


def font(size, bold=False):
    candidates = [os.environ.get("WHITEBOARD_FONT"),
                  "C:/Windows/Fonts/msyhbd.ttc" if bold else "C:/Windows/Fonts/msyh.ttc",
                  "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return ImageFont.truetype(candidate, round(size))
    raise ValueError("缺少中文字体，请将 WHITEBOARD_FONT 指向可用中文字体文件。")


def lines_for(draw, text, text_font, width, maximum):
    lines = []
    current = ""
    for character in text:
        if character == "\n":
            lines.append(current)
            current = ""
        elif draw.textlength(current + character, font=text_font) > width:
            lines.append(current)
            current = character
        else:
            current += character
    if current:
        lines.append(current)
    if len(lines) > maximum:
        raise ValueError(f"文本过长，请缩短后重新送审：{text}")
    return lines


def text_block(draw, text, x, y, width, size, maximum=2, fill=TEXT, bold=False):
    text_font = font(size, bold)
    lines = lines_for(draw, text, text_font, width, maximum)
    for index, line in enumerate(lines):
        draw.text((round(x), round(y + index * size * 1.38)), line, font=text_font, fill=fill)
    return len(lines) * size * 1.38


def canvas(plan, title, caption=""):
    width = plan["settings"]["width"]
    height = plan["settings"]["height"]
    scale = width / 1280
    image = Image.new("RGB", (width, height), BACKGROUND)
    draw = ImageDraw.Draw(image)
    text_block(draw, title, 48 * scale, 32 * scale, width - 96 * scale, 34 * scale, 2, bold=True)
    if caption:
        text_block(draw, caption, 48 * scale, 120 * scale, width - 96 * scale, 21 * scale, 1, fill=MUTED)
    draw.line((48 * scale, 162 * scale, width - 48 * scale, 162 * scale), fill="#CCDBD9", width=max(1, round(2 * scale)))
    return image, draw, scale


def draw_map(plan, title, entries, path, root_title=None):
    from handwriting import is_handwritten, draw_handwritten_map
    if is_handwritten(plan):
        draw_handwritten_map(plan, title, entries, path, root_title)
        return
    image, draw, scale = canvas(plan, plan["title"], title)
    width, height = image.size
    root = (48 * scale, 326 * scale, 356 * scale, 468 * scale)
    draw.rounded_rectangle(root, radius=18 * scale, fill=BLUE)
    root_text = root_title or plan["title"]
    root_lines = lines_for(draw, root_text, font(27 * scale, True), 268 * scale, 3)
    top = 397 * scale - len(root_lines) * 27 * scale * 1.38 / 2
    text_block(draw, root_text, 68 * scale, top, 268 * scale, 27 * scale, 3, fill="#FFFFFF", bold=True)
    require_count = 4
    if len(entries) > require_count:
        raise ValueError("单页导图最多四个分支。")
    slot_height = 110 * scale
    first_y = 397 * scale - (len(entries) - 1) * slot_height / 2
    for index, entry in enumerate(entries):
        y = first_y + index * slot_height
        branch_color = BLUE if index % 2 == 0 else "#4C795D"
        draw.line((356 * scale, 397 * scale, 406 * scale, 397 * scale), fill=branch_color, width=max(2, round(3 * scale)))
        draw.line((406 * scale, 397 * scale, 406 * scale, y, 448 * scale, y), fill=branch_color, width=max(2, round(3 * scale)))
        draw.rounded_rectangle((448 * scale, y - 45 * scale, width - 48 * scale, y + 45 * scale), radius=12 * scale, fill=GREEN)
        text_block(draw, entry, 474 * scale, y - 33 * scale, width - 550 * scale, 25 * scale, 2, bold=True)
    image.save(path)


def draw_board(plan, timeline, current, path):
    from handwriting import is_handwritten, draw_frame
    if is_handwritten(plan):
        draw_frame(plan, timeline, current).save(path)
        return
    if current:
        chapter = next(item for item in plan["chapters"] if item["id"] == current["chapter_id"])
        caption = chapter["title"]
    else:
        caption = "课程开始"
    image, draw, scale = canvas(plan, plan["title"], caption)
    if current:
        visible = [point for point in timeline["points"] if point["chapter_id"] == current["chapter_id"] and point["page"] == current["page"] and point["content_time"] <= current["content_time"]]
        for index, point in enumerate(visible):
            y = (193 + index * 118) * scale
            active = point["id"] == current["id"]
            draw.rounded_rectangle((48 * scale, y, 966 * scale, y + 107 * scale), radius=12 * scale, fill=GREEN if active else BACKGROUND)
            number = timeline["points"].index(point) + 1
            text_block(draw, f"{number}.", 66 * scale, y + 14 * scale, 58 * scale, 26 * scale, 1, fill=BLUE, bold=True)
            text_block(draw, point["title"], 130 * scale, y + 10 * scale, 812 * scale, 27 * scale, 1, fill=BLUE if active else TEXT, bold=True)
            text_block(draw, point.get("detail", ""), 130 * scale, y + 50 * scale, 812 * scale, 20 * scale, 2, fill=MUTED)
    image.save(path)


def create_visuals(job, state, plan, timeline, destination=None):
    target = destination or job / "deliverables"
    target.mkdir(parents=True, exist_ok=True)
    from handwriting import is_handwritten
    if is_handwritten(plan):
        from mindmap import render_maps
        intro, detailed = render_maps(plan, timeline, target)
    else:
        intro, detailed = [], []
        titles = [chapter["title"] for chapter in plan["chapters"]]
        for index in range(0, len(titles), 4):
            path = target / f"导图-章节总览-{index // 4 + 1:02}.png"
            draw_map(plan, "要点预览", titles[index:index+4], path)
            intro.append(path)
        for chapter_index, chapter in enumerate(plan["chapters"], 1):
            points = [point["title"] for point in timeline["points"] if point["chapter_id"] == chapter["id"]]
            for index in range(0, len(points), 4):
                path = target / f"导图-第{chapter_index:02}章-{index // 4+1:02}.png"
                draw_map(plan, "黄金要点回顾", points[index:index+4], path, chapter["title"])
                detailed.append(path)
    with Image.open(job / "work/source.png") as source:
        crop = plan["crop"]
        width, height = source.size
        cw, ch = crop["w"] * width, crop["h"] * height
        side = min(cw, ch)
        left = crop["x"] * width + (cw - side) / 2
        top = crop["y"] * height + (ch - side) / 2
        face = source.crop((round(left), round(top), round(left + side), round(top + side))).resize((400, 400), Image.Resampling.LANCZOS)
    preview = Image.new("RGB", (440, 440), BACKGROUND)
    mask = Image.new("L", (400, 400), 0)
    ImageDraw.Draw(mask).ellipse((1, 1, 399, 399), fill=255)
    preview.paste(face, (20, 20), mask)
    preview.save(target / "crop-preview.png")
    # Validate board typography for every state before allowing user approval.
    for point in timeline["points"]:
        draw_board(plan, timeline, point, job / "work/layout-check.png")
    from handwriting import is_handwritten, draw_frame, speaker_layout
    if is_handwritten(plan):
        composed = draw_frame(plan, timeline, timeline["points"][-1])
        size, x, y = speaker_layout(plan)
        speaker = face.resize((size, size), Image.Resampling.LANCZOS)
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).ellipse((1, 1, size-2, size-2), fill=255)
        composed.paste(speaker, (x, y), mask)
        composed.save(target / "board-preview.png")
        margin = round(plan["settings"]["width"]*0.06)
        composed.crop((x-margin, y-margin, x+size+margin, y+size+margin)).save(target / "crop-preview.png")
    else:
        draw_board(plan, timeline, timeline["points"][-1], target / "board-preview.png")
    return {"intro": intro, "maps": intro + detailed if destination is None else detailed}
