"""Two-level blue mind maps with readable, lossless pagination."""

from functools import lru_cache
import math
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont

BLUE = "#4D7EFF"
TEXT = "#34383D"


def map_tree(plan, timeline):
    points = {point["id"]: point for point in timeline["points"]}
    custom = plan.get("mindmap")
    if custom is None:
        return [{"title": chapter["title"], "leaves": [
            {"text": point["title"], "point_ids": [point["id"]]}
            for point in timeline["points"] if point["chapter_id"] == chapter["id"]]}
            for chapter in plan["chapters"]]
    if not isinstance(custom, dict) or set(custom) != {"branches"}:
        raise ValueError("mindmap 仅包含 branches；中心主题使用视频标题。")
    branches = custom["branches"]
    if not isinstance(branches, list) or not branches:
        raise ValueError("思维导图至少需要一个一级分支。")
    result = []
    for branch in branches:
        if not isinstance(branch, dict) or set(branch) != {"title", "leaves"}:
            raise ValueError("一级分支只能包含 title 和 leaves，最多展开到第二级。")
        if not isinstance(branch["title"], str) or not 0 < len(branch["title"]) <= 24:
            raise ValueError("思维导图一级分支名请控制在 24 字符以内。")
        if not isinstance(branch["leaves"], list) or not branch["leaves"]:
            raise ValueError("每个一级分支至少要有一个二级要点。")
        leaves = []
        for leaf in branch["leaves"]:
            if not isinstance(leaf, dict) or set(leaf) != {"text", "point_ids"}:
                raise ValueError("二级要点仅包含 text 和 point_ids，不能继续添加子分支。")
            if not isinstance(leaf["text"], str) or not 0 < len(leaf["text"]) <= 32:
                raise ValueError("思维导图二级短句请控制在 32 字符以内。")
            if not isinstance(leaf["point_ids"], list) or not leaf["point_ids"] or any(identifier not in points for identifier in leaf["point_ids"]):
                raise ValueError("每个导图短句都需要引用有效的黄金要点编号。")
            leaves.append({"text": leaf["text"], "point_ids": list(leaf["point_ids"])})
        result.append({"title": branch["title"], "leaves": leaves})
    return result


def paginate(branches, overview=False):
    if overview:
        return [[{"title": branch["title"], "leaves": []} for branch in branches[start:start+5]] for start in range(0, len(branches), 5)]
    pages = []
    page = []
    count = 0
    for branch in branches:
        for start in range(0, len(branch["leaves"]), 3):
            piece = {"title": branch["title"] + ("（续）" if start else ""), "leaves": branch["leaves"][start:start+3]}
            if page and (len(page) >= 3 or count+len(piece["leaves"]) > 6 or start):
                pages.append(page)
                page, count = [], 0
            page.append(piece)
            count += len(piece["leaves"])
    if page:
        pages.append(page)
    return pages


@lru_cache(maxsize=40)
def map_font(size, bold=False):
    candidate = "C:/Windows/Fonts/msyhbd.ttc" if bold else "C:/Windows/Fonts/msyh.ttc"
    if not Path(candidate).is_file():
        raise ValueError("思维导图需要可用中文字体，请检查微软雅黑字体文件。")
    return ImageFont.truetype(candidate, round(size))


def text_lines(draw, text, text_font, maximum_width, maximum_lines=3):
    from visuals import lines_for
    return lines_for(draw, text, text_font, maximum_width, maximum_lines)


def label(image, text, x, centre_y, width, size, bold=False, fill=TEXT, centred=False):
    draw = ImageDraw.Draw(image)
    text_font = map_font(size, bold)
    lines = text_lines(draw, text, text_font, width)
    if centred and len(lines) > 1:
        for index in range(len(lines)-1, 0, -1):
            while len(lines[index-1]) > len(lines[index])+1:
                moved = lines[index-1][-1]+lines[index]
                if draw.textlength(moved, font=text_font) > width:
                    break
                lines[index-1] = lines[index-1][:-1]
                lines[index] = moved
    line_height = size*1.4
    top = centre_y-len(lines)*line_height/2
    for index, line in enumerate(lines):
        line_x = x+(width-draw.textlength(line, font=text_font))/2 if centred else x
        draw.text((line_x, top+index*line_height), line, font=text_font, fill=fill, anchor="lt")
    return max((draw.textlength(line, font=text_font) for line in lines), default=0)


def draw_bus(image, parent, children, spine_x, radius, line_width):
    """One straight shared spine, with a quarter-circle exit for each child."""
    from handwriting import draw_path
    parent_y = parent[1]
    exits = []
    for end_x, child_y in children:
        corner = min(radius, end_x-spine_x, abs(child_y-parent_y)*0.38)
        if abs(child_y-parent_y) < 0.5:
            corner = 0
        attach_y = child_y+corner if child_y < parent_y else child_y-corner
        exits.append((end_x, child_y, corner, attach_y))
    draw_path(image, [parent, (spine_x, parent_y)], 1, line_width, color=BLUE)
    minimum = min([parent_y]+[item[3] for item in exits])
    maximum = max([parent_y]+[item[3] for item in exits])
    if maximum > minimum:
        draw_path(image, [(spine_x, minimum), (spine_x, maximum)], 1, line_width, color=BLUE)
    for end_x, child_y, corner, attach_y in exits:
        if corner == 0:
            vertices = [(spine_x, child_y), (end_x, child_y)]
        else:
            centre_x, centre_y = spine_x+corner, attach_y
            direction = 1 if child_y < parent_y else -1
            vertices = []
            for index in range(25):
                angle = math.radians(180+direction*90*index/24)
                vertices.append((centre_x+corner*math.cos(angle), centre_y+corner*math.sin(angle)))
            vertices.append((end_x, child_y))
        draw_path(image, vertices, 1, line_width, color=BLUE)


def draw_tree(plan, branches, path, overview=False, page_number=None, tight=False):
    width, height = plan["settings"]["width"], plan["settings"]["height"]
    portrait = height > width
    size = width/720*20 if portrait else width/1280*25
    root_size = size*0.96
    margin = width*0.02
    top = height*0.095 if portrait else height*0.10
    bottom = height*0.605 if portrait else height*0.90
    image = Image.new("RGB", (width, height), "#FFFFFF")
    draw = ImageDraw.Draw(image)
    text_font = map_font(size)
    root_font = map_font(root_size, True)
    root_padding = size*0.65
    root_lines = text_lines(draw, plan["title"], root_font, width*0.23-root_padding*2)
    root_width = max(size*4, max(draw.textlength(line, font=root_font) for line in root_lines)+root_padding*2)
    root_height = max(size*2.4, len(root_lines)*root_size*1.4+size*0.8)
    root_gap = size*2.3
    leaf_gap = size*2.4
    label_gap = size*0.4
    main_x = root_width+root_gap
    main_width = width-main_x-margin*2 if overview else width*0.225
    leaf_width = width-margin*2-main_x-main_width-leaf_gap-label_gap

    def measure(text, maximum_width):
        lines = text_lines(draw, text, text_font, maximum_width)
        return max(draw.textlength(line, font=text_font) for line in lines), len(lines)*size*1.4

    metrics = []
    required_slot = size*1.9
    right_edge = root_width
    for branch in branches:
        used, main_height = measure(branch["title"], main_width)
        leaf_metrics = [measure(leaf["text"], leaf_width) for leaf in branch["leaves"]]
        weight = max(1, len(branch["leaves"]))
        required_slot = max(required_slot, main_height/weight+size*0.55,
                            max((item[1]+size*0.55 for item in leaf_metrics), default=0))
        leaf_x = main_x+used+label_gap+leaf_gap
        right_edge = max(right_edge, main_x+used,
                         leaf_x+max((item[0] for item in leaf_metrics), default=0) if leaf_metrics else 0)
        metrics.append({"used": used, "leaf_x": leaf_x})
    weights = [max(1, len(branch["leaves"])) for branch in branches]
    total = sum(weights)
    group_gap = size*0.9
    slot = min(required_slot, (bottom-top-group_gap*(len(branches)-1))/total)
    if slot < required_slot-0.01:
        raise ValueError("导图分支过密，请精简文案或拆分页面。")
    content_height = slot*total+group_gap*(len(branches)-1)
    root_y = (top+bottom)/2
    centres = []
    cursor = root_y-content_height/2
    for weight in weights:
        centres.append(cursor+weight*slot/2)
        cursor += weight*slot+group_gap
    offset = (width-right_edge)/2
    # Supersample the central blue node to keep its rounded edges clean.
    sampling = 3
    root_mask = Image.new("L", (round(root_width*sampling), round(root_height*sampling)), 0)
    ImageDraw.Draw(root_mask).rounded_rectangle((0, 0, root_mask.width-1, root_mask.height-1), radius=round(min(root_height*0.30, size*0.9)*sampling), fill=255)
    root_mask = root_mask.resize((round(root_width), round(root_height)), Image.Resampling.LANCZOS)
    image.paste(BLUE, (round(offset), round(root_y-root_height/2)), root_mask)
    label(image, plan["title"], offset+root_padding, root_y, root_width-root_padding*2, root_size, True, "#FFFFFF", centred=True)
    root_end = offset+root_width
    line_width = max(2, round(width/1280*2.5))
    radius = size*0.45
    main_children = [(offset+main_x-label_gap, centre_y) for centre_y in centres]
    draw_bus(image, (root_end, root_y), main_children, root_end+root_gap*0.56, radius, line_width)
    for branch, centre_y, weight, metric in zip(branches, centres, weights, metrics):
        label(image, branch["title"], offset+main_x, centre_y, main_width, size)
        if overview:
            continue
        next_start = (offset+main_x+metric["used"]+label_gap, centre_y)
        leaf_x = offset+metric["leaf_x"]
        leaf_children = []
        for index, leaf in enumerate(branch["leaves"]):
            leaf_y = centre_y+(index-(weight-1)/2)*slot
            leaf_end = (leaf_x-label_gap, leaf_y)
            leaf_children.append(leaf_end)
            label(image, leaf["text"], leaf_x, leaf_y, leaf_width, size)
        bend = next_start[0]+(leaf_children[0][0]-next_start[0])*0.52
        draw_bus(image, next_start, leaf_children, bend, radius, line_width)
    if page_number:
        ImageDraw.Draw(image).text((width-margin, top-size*2), page_number, font=map_font(size*0.7), fill=TEXT, anchor="rt")
    if tight:
        bounds = ImageChops.difference(image, Image.new("RGB", image.size, "#FFFFFF")).getbbox()
        if bounds:
            padding = round(size*1.2)
            image = image.crop((max(0, bounds[0]-padding), max(0, bounds[1]-padding),
                                min(width, bounds[2]+padding), min(height, bounds[3]+padding)))
    image.save(path)


def render_maps(plan, timeline, target):
    branches = map_tree(plan, timeline)
    intro, detailed = [], []
    for overview, result, prefix in ((True, intro, "总览"), (False, detailed, "回顾")):
        pages = paginate(branches, overview)
        for index, page in enumerate(pages, 1):
            path = target / f"导图-{prefix}-{index:02}.png"
            number = f"{index}/{len(pages)}" if len(pages) > 1 else None
            draw_tree(plan, page, path, overview, number)
            result.append(path)
    return intro, detailed
