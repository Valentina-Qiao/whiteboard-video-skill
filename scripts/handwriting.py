"""Local raster handwriting animation and a portrait tutorial composition."""

from functools import lru_cache
import math
import os
from pathlib import Path
import subprocess

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

INK = "#101010"


@lru_cache(maxsize=64)
def hand_font(size):
    candidates = [os.environ.get("WHITEBOARD_HAND_FONT"), str(Path(__file__).resolve().parent.parent / "assets/fonts/Xiaolai-Regular.ttf"), "C:/Windows/Fonts/LXGWWenKai-Regular.ttf", "C:/Windows/Fonts/simkai.ttf"]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return ImageFont.truetype(candidate, size)
    raise ValueError("缺少手写字体，请将 WHITEBOARD_HAND_FONT 指向楷体或手写字体文件。")


def is_handwritten(plan):
    return plan.get("visual_style", "classic") == "handwritten"


def speaker_layout(plan):
    width, height = plan["settings"]["width"], plan["settings"]["height"]
    if is_handwritten(plan) and height > width:
        size = round(width * 0.35) // 2 * 2
        return size, (width - size) // 2, round(height * 0.80 - size / 2)
    size = round(height * 0.29) // 2 * 2
    return size, width - size - 36, height - size - 36


def reference_regions(plan):
    width, height = plan["settings"]["width"], plan["settings"]["height"]
    if height > width:
        return {"board": (0.04*width, 0.078*height, 0.96*width, 0.625*height),
                "subtitles": (0, round(0.635*height), width, round(0.690*height))}
    return {"board": (0.04*width, 0.07*height, width-290*height/720, 0.85*height),
            "subtitles": (0, round(0.89*height), round(width-290*height/720), height)}


@lru_cache(maxsize=16)
def speaker_decoration(width, height, size, x, y):
    scale = width/720 if height > width else height/720
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    pad = round(54*scale)
    extent = size + 2*pad
    rows, columns = np.mgrid[:extent, :extent]
    centre = (extent-1)/2
    radius = np.sqrt((columns-centre)**2 + (rows-centre)**2)
    inner = size/2
    white_edge = 2.5*scale
    blue_width = 6.5*scale
    outer = inner + white_edge + blue_width
    ring = ((radius >= inner+white_edge) & (radius <= outer)).astype(np.uint8)*255
    ring_mask = Image.fromarray(ring)
    halo = Image.new("RGBA", (extent, extent), "#1295F8")
    halo.putalpha(ring_mask.filter(ImageFilter.GaussianBlur(14*scale)).point(lambda value: min(120, round(value*1.2))))
    near = Image.new("RGBA", (extent, extent), "#35ACFF")
    near.putalpha(ring_mask.filter(ImageFilter.GaussianBlur(4*scale)).point(lambda value: min(145, round(value*1.2))))
    halo = Image.alpha_composite(halo, near)
    if height > width:
        lane_bottom = round(0.690*height)
        fade = np.clip((rows+y-pad-lane_bottom-1)/(18*scale), 0, 1)
        faded_alpha = (np.asarray(halo.getchannel("A"))*fade).astype(np.uint8)
        halo.putalpha(Image.fromarray(faded_alpha))
    angle = (np.arctan2(rows-centre, columns-centre) + math.pi)/(2*math.pi)
    rgba = np.zeros((extent, extent, 4), dtype=np.uint8)
    rgba[:, :, 0] = (17 + 26*np.cos(angle*2*math.pi)**2).astype(np.uint8)
    rgba[:, :, 1] = (148 + 18*np.sin(angle*2*math.pi)).astype(np.uint8)
    rgba[:, :, 2] = 237
    rgba[:, :, 3] = ring
    white = (radius >= inner-1) & (radius < inner+white_edge)
    rgba[white] = (255, 255, 255, 255)
    rim = (radius > outer) & (radius < outer+scale)
    rgba[rim] = (116, 201, 255, 205)
    halo = Image.alpha_composite(halo, Image.fromarray(rgba))
    layer.alpha_composite(halo, (x-pad, y-pad))
    return layer


def decorate_speaker(image, plan):
    size, x, y = speaker_layout(plan)
    result = Image.alpha_composite(image.convert("RGBA"), speaker_decoration(*image.size, size, x, y)).convert("RGB")
    # Keep the user's entire caption lane empty, including any soft halo spill.
    ImageDraw.Draw(result).rectangle(reference_regions(plan)["subtitles"], fill="#FFFFFF")
    return result


def thin_glyph(mask):
    """Zhang-Suen thinning gives a drawable centreline without a stroke database."""
    pixels = np.pad(np.asarray(mask) > 50, 1)
    while True:
        removed = 0
        for second_pass in (False, True):
            p = [pixels[:-2, 1:-1], pixels[:-2, 2:], pixels[1:-1, 2:], pixels[2:, 2:],
                 pixels[2:, 1:-1], pixels[2:, :-2], pixels[1:-1, :-2], pixels[:-2, :-2]]
            count = sum(item.astype(np.uint8) for item in p)
            transitions = sum((~p[index] & p[(index + 1) % 8]).astype(np.uint8) for index in range(8))
            if second_pass:
                allowed = ~(p[0] & p[2] & p[6]) & ~(p[0] & p[4] & p[6])
            else:
                allowed = ~(p[0] & p[2] & p[4]) & ~(p[2] & p[4] & p[6])
            erase = pixels[1:-1, 1:-1] & (count >= 2) & (count <= 6) & (transitions == 1) & allowed
            removed += int(erase.sum())
            pixels[1:-1, 1:-1][erase] = False
        if not removed:
            break
    return pixels[1:-1, 1:-1]


def centreline_paths(skeleton):
    rows, columns = np.nonzero(skeleton)
    remaining = set(zip(columns.tolist(), rows.tolist()))
    paths = []
    while remaining:
        start = min(remaining, key=lambda point: (point[1] + point[0] * 0.25, point[0]))
        remaining.remove(start)
        path = [start]
        while True:
            x, y = path[-1]
            adjacent = [(x + dx, y + dy) for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1), (1, 1), (-1, 1), (1, -1), (-1, -1)) if (x + dx, y + dy) in remaining]
            if not adjacent:
                break
            if len(path) > 1:
                dx, dy = x - path[-2][0], y - path[-2][1]
                point = max(adjacent, key=lambda candidate: (candidate[0] - x) * dx + (candidate[1] - y) * dy)
            else:
                point = adjacent[0]
            remaining.remove(point)
            path.append(point)
        paths.append(path)
    return paths


@lru_cache(maxsize=1200)
def glyph(character, size):
    text_font = hand_font(size)
    width = max(2, math.ceil(text_font.getlength(character)) + 4)
    mask = Image.new("L", (width, math.ceil(size * 1.55)), 0)
    ImageDraw.Draw(mask).text((1, 0), character, font=text_font, fill=255)
    paths = centreline_paths(thin_glyph(mask))
    return mask, paths


def reveal_glyph(character, size, progress):
    mask, paths = glyph(character, size)
    if progress >= 1:
        return mask, None
    brush = Image.new("L", mask.size, 0)
    draw = ImageDraw.Draw(brush)
    count = sum(len(path) for path in paths)
    budget = round(count * max(0, progress))
    pen = None
    radius = max(2, round(size * 0.085))
    for path in paths:
        visible = path[:budget]
        if not visible:
            break
        if len(visible) > 1:
            draw.line(visible, fill=255, width=radius * 2, joint="curve")
        for x, y in (visible[0], visible[-1]):
            draw.ellipse((x-radius, y-radius, x+radius, y+radius), fill=255)
        pen = visible[-1]
        budget -= len(visible)
    return ImageChops.multiply(mask, brush), pen


def write_text(image, text, x, y, width, size, progress=1, maximum=2, pen=True, centre=False, handwritten=True):
    from visuals import lines_for, font
    size = round(size)
    text_font = hand_font(size) if handwritten else font(size, True)
    draw = ImageDraw.Draw(image)
    lines = lines_for(draw, text, text_font, width, maximum)
    total = sum(len(line) for line in lines)
    budget = max(0, min(1, progress)) * total
    pen_position = None
    for row, line in enumerate(lines):
        cursor = x + (width - draw.textlength(line, font=text_font)) / 2 if centre else x
        for character in line:
            fraction = max(0, min(1, budget))
            if fraction > 0:
                if handwritten:
                    mask, nib = reveal_glyph(character, size, fraction)
                    image.paste(INK, (round(cursor), round(y + row * size * 1.38)), mask)
                    if nib:
                        pen_position = (cursor + nib[0], y + row * size * 1.38 + nib[1])
                else:
                    draw.text((cursor, y + row * size * 1.38), character, font=text_font, fill=INK)
            budget -= 1
            cursor += draw.textlength(character, font=text_font)
    if pen and pen_position and 0 < progress < 1:
        px, py = pen_position
        draw.line((px + 2, py - 2, px + 12, py - 19), fill="#2B2B2B", width=max(3, size // 10))
        draw.polygon([(px, py), (px + 5, py - 4), (px + 2, py - 6)], fill=INK)


def rounded_rectangle_path(left, top, right, bottom, radius):
    radius = min(radius, (right-left)/2, (bottom-top)/2)
    vertices = [(left+radius, top), (right-radius, top)]
    steps = max(12, math.ceil(radius*1.5))
    for cx, cy, start in ((right-radius, top+radius, -90),
                          (right-radius, bottom-radius, 0),
                          (left+radius, bottom-radius, 90),
                          (left+radius, top+radius, 180)):
        for index in range(steps+1):
            angle = math.radians(start+90*index/steps)
            vertices.append((cx+radius*math.cos(angle), cy+radius*math.sin(angle)))
    vertices.append(vertices[0])
    return vertices


def draw_path(image, vertices, progress, width=2, color=INK):
    if progress <= 0:
        return
    lengths = [math.dist(start, end) for start, end in zip(vertices, vertices[1:])]
    budget = sum(lengths) * max(0, min(1, progress))
    visible = [vertices[0]]
    for start, end, length in zip(vertices, vertices[1:], lengths):
        fraction = min(1, budget / max(length, 0.001))
        if fraction <= 0:
            break
        tip = (start[0] + (end[0] - start[0]) * fraction, start[1] + (end[1] - start[1]) * fraction)
        visible.append(tip)
        budget -= length
    if len(visible) < 2:
        return
    # Supersample only the path's small bounding region for smooth moving edges.
    padding = width+2
    left = max(0, math.floor(min(x for x, y in visible)-padding))
    top = max(0, math.floor(min(y for x, y in visible)-padding))
    right = min(image.width, math.ceil(max(x for x, y in visible)+padding))
    bottom = min(image.height, math.ceil(max(y for x, y in visible)+padding))
    sampling = 3
    mask = Image.new("L", ((right-left)*sampling, (bottom-top)*sampling), 0)
    draw = ImageDraw.Draw(mask)
    points = [((x-left)*sampling, (y-top)*sampling) for x, y in visible]
    draw.line(points, fill=255, width=max(1, round(width*sampling)), joint="curve")
    radius = width*sampling/2
    for x, y in (points[0], points[-1]):
        draw.ellipse((x-radius, y-radius, x+radius, y+radius), fill=255)
    mask = mask.resize((right-left, bottom-top), Image.Resampling.LANCZOS)
    image.paste(color, (left, top), mask)


def point_layout(plan, point, index):
    width, height = plan["settings"]["width"], plan["settings"]["height"]
    portrait = height > width
    scale = width/720 if portrait else height/720
    custom = point.get("layout", {})
    if portrait:
        left = custom.get("x", 0.055)*width
        top = custom.get("y", 0.155 + index*0.12)*height
        available = custom.get("w", 0.89)*width
    else:
        left, top, available = 62*scale, (202 + index*100)*scale, width-352*scale
    size = custom.get("font_size", 33)*scale
    detail_size = custom.get("detail_size", 25)*scale
    framed = point.get("frame", False)
    box_height = size*1.65 + 10*scale if framed else size*1.45
    detail_y = custom["detail_y"]*height if "detail_y" in custom else top+box_height+8*scale
    bottom = max(top+box_height, detail_y+detail_size*1.4 if point.get("detail") else 0)
    board = reference_regions(plan)["board"]
    if not (board[0] <= left < left+available <= board[2]+1 and board[1] <= min(top, detail_y) and bottom <= board[3]):
        raise ValueError(f"要点 {point['id']} 超出白板书写范围，请调整 layout 或换页。")
    return {"left": left, "top": top, "right": left+available, "box_bottom": top+box_height,
            "bottom": bottom, "size": size, "detail_size": detail_size, "detail_y": detail_y,
            "frame": framed, "scale": scale}


def draw_frame(plan, timeline, current, elapsed=None, subtitle="", pen=True):
    width, height = plan["settings"]["width"], plan["settings"]["height"]
    portrait = height > width
    scale = width / 720 if portrait else height / 720
    image = Image.new("RGB", (width, height), "#FFFFFF")
    title_y = height*0.078 if portrait else 48*scale
    write_text(image, plan["title"], 30*scale, title_y, width-60*scale, 37*scale, centre=True, pen=False)
    if current:
        chapter = next(item for item in plan["chapters"] if item["id"] == current["chapter_id"])
        if plan["settings"].get("show_chapter_title", False):
            write_text(image, chapter["title"], 36*scale, 160*scale, width-72*scale, 25*scale, centre=True, pen=False, maximum=1)
        visible = [point for point in timeline["points"] if point["chapter_id"] == current["chapter_id"] and point["page"] == current["page"] and point["content_time"] <= current["content_time"]]
        placements = {point["id"]: point_layout(plan, point, index) for index, point in enumerate(visible)}
        for index, point in enumerate(visible):
            layout = placements[point["id"]]
            left, top, right = layout["left"], layout["top"], layout["right"]
            duration = point.get("write_seconds", 2.4)
            progress = 1 if point["id"] != current["id"] or elapsed is None else max(0, min(1, elapsed / duration))
            if point.get("link_from") and index and progress > 0:
                previous = placements[point["link_from"]]
                if abs(previous["top"] - top) < 25*scale:
                    arrow_y = (top+layout["box_bottom"])/2
                    start, end = (previous["right"]+12*scale, arrow_y), (left-12*scale, arrow_y)
                    arrow = [start, end, (end[0]-8*scale, end[1]-5*scale), end, (end[0]-8*scale, end[1]+5*scale)]
                else:
                    start = ((previous["left"]+previous["right"])/2, previous["bottom"]+8*scale)
                    end = ((left+right)/2, top-12*scale)
                    arrow = [start, (start[0], end[1]), end, (end[0]-5*scale, end[1]-8*scale), end, (end[0]+5*scale, end[1]-8*scale)]
                draw_path(image, arrow, progress/0.10, max(2, round(2*scale)))
            if layout["frame"]:
                bottom = layout["box_bottom"]
                radius = min(15*scale, (bottom-top)*0.28)
                outline = rounded_rectangle_path(left, top, right, bottom, radius)
                draw_path(image, outline, (progress-0.10)/0.18, max(2, round(2*scale)))
            text_progress = (progress-0.28)/0.46
            title_inset = 8*scale if layout["frame"] else 0
            write_text(image, point["title"], left+8*scale, top+title_inset, right-left-16*scale, layout["size"], text_progress, centre=True, maximum=1, pen=pen)
            write_text(image, point.get("detail", ""), left, layout["detail_y"], right-left, layout["detail_size"], (progress-0.74)/0.26, centre=True, maximum=1, pen=pen)
    image = decorate_speaker(image, plan)
    if subtitle and plan["settings"].get("render_subtitles", False):
        subtitle_y = height * 0.681 if portrait else height * 0.894
        write_text(image, subtitle, 34*scale, subtitle_y, width-68*scale if portrait else width-310*scale, 29*scale if portrait else 24*scale, maximum=2, centre=True, pen=False, handwritten=False)
    return image


def draw_handwritten_map(plan, title, entries, path, root_title=None):
    from mindmap import draw_tree
    map_plan = {**plan, "title": root_title or plan["title"]}
    branches = [{"title": entry, "leaves": []} for entry in entries]
    draw_tree(map_plan, branches, path, overview=True)


def subtitle_cues(transcript, timeline, portrait):
    maximum = 20 if portrait else 38
    cues = []
    deleted = set(timeline["deleted_ids"])
    for segment in transcript["segments"]:
        if segment["id"] in deleted:
            continue
        buffer = []
        start = None
        end = None
        for word in segment["words"] or [segment]:
            if word["id"] in deleted:
                continue
            midpoint = (word["start"] + word["end"])/2
            if not any(left <= midpoint < right for left, right in timeline["keep"]):
                continue
            if buffer and (len("".join(buffer)) + len(word["text"]) > maximum or word["start"] - start > 3.2):
                cues.append({"start": start, "end": end, "text": "".join(buffer).strip()})
                buffer = []
            if not buffer:
                start = word["start"]
            buffer.append(word["text"])
            end = word["end"]
        if buffer:
            cues.append({"start": start, "end": end, "text": "".join(buffer).strip()})
    return cues


def animate_background(plan, timeline, current, content_start, source_start, frames, cues, output, ffmpeg, log):
    width, height, fps = (plan["settings"][key] for key in ("width", "height", "fps"))
    temporary = output.with_name(output.stem + ".partial.mp4")
    arguments = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}", "-r", str(fps), "-i", "pipe:0", "-an", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-pix_fmt", "yuv420p", str(temporary)]
    with log.open("w", encoding="utf-8") as messages:
        process = subprocess.Popen(arguments, stdin=subprocess.PIPE, stdout=messages, stderr=messages)
        try:
            relevant = [cue for cue in cues if cue["end"] >= source_start and cue["start"] < source_start + frames/fps]
            for frame in range(frames):
                source_time = source_start + frame/fps
                caption = next((cue["text"] for cue in relevant if cue["start"] <= source_time < cue["end"]), "")
                elapsed = content_start + frame/fps - current["content_time"] if current else None
                image = draw_frame(plan, timeline, current, elapsed, caption)
                process.stdin.write(image.tobytes())
            process.stdin.close()
            if process.wait() != 0:
                raise ValueError(f"手写白板渲染失败，请查看 {log}")
            os.replace(temporary, output)
        except BaseException:
            process.kill()
            process.wait()
            raise
