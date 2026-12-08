"""Local media engine for the review-first whiteboard video skill."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import uuid

RUNTIME = Path(os.environ.get("WHITEBOARD_RUNTIME", "F:/Software part/codex/agent-runtime/whiteboard-video-skill"))
if (RUNTIME / "python").is_dir():
    sys.path.insert(0, str(RUNTIME / "python"))
os.environ.setdefault("HF_HOME", str(RUNTIME / "models"))
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
ENGINE_VERSION = "1.3.2"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def atomic_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def write_json(path, value):
    atomic_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def file_hash(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


@contextlib.contextmanager
def task_lock(job):
    job.mkdir(parents=True, exist_ok=True)
    with (job / ".agent.lock").open("a+b") as handle:
        handle.seek(0)
        handle.write(b"0")
        handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ValueError("该任务正在被另一进程处理，请稍后重试。") from error
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def ffmpeg():
    executable = os.environ.get("WHITEBOARD_FFMPEG") or shutil.which("ffmpeg")
    if executable:
        return executable
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError as error:
        raise ValueError("缺少 FFmpeg，请运行 run.ps1 setup。") from error


def run_media(arguments, log):
    log = Path(log)
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("w", encoding="utf-8") as output:
        output.write(json.dumps(list(map(str, arguments)), ensure_ascii=False) + "\n")
        output.flush()
        result = subprocess.run([ffmpeg(), "-hide_banner", "-nostdin", "-y", *map(str, arguments)],
                                stdout=output, stderr=output, shell=False)
    if result.returncode:
        raise ValueError(f"FFmpeg 处理失败，请查看 {log}")


def probe(path):
    import av
    with av.open(str(path)) as container:
        video = next(iter(container.streams.video), None)
        audio = next(iter(container.streams.audio), None)
        require(video is not None, "素材没有视频轨道。")
        duration = container.duration / av.time_base if container.duration else float(video.duration * video.time_base)
        require(math.isfinite(duration) and duration > 0, "无法读取有效视频时长。")
        return {"duration": duration, "width": video.width, "height": video.height,
                "video_index": video.index, "audio_index": audio.index if audio else None,
                "audio_tracks": [{"index": item.index, "name": item.metadata.get("title", "")} for item in container.streams.audio]}


def clock(seconds):
    milliseconds = round(max(0, seconds) * 1000)
    minutes, remainder = divmod(milliseconds, 60000)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{remainder / 1000:06.3f}"


def init_task(args, job):
    require(not (job / "job.json").exists(), "这个任务已存在。请使用 status 或选择新的任务目录。")
    source = Path(args.video).resolve(strict=True)
    info = probe(source)
    require(info["audio_index"] is not None, "原片没有音轨，无法进行口播剪辑。")
    if args.audio_index is not None:
        require(args.audio_index in [track["index"] for track in info["audio_tracks"]], "指定的音轨编号无效。")
        info["audio_index"] = args.audio_index
    for name in ("work", "deliverables"):
        (job / name).mkdir(exist_ok=True)
    thumbnail = job / "work/source.png"
    run_media(["-i", source, "-map", f"0:{info['video_index']}", "-frames:v", "1", thumbnail], job / "work/thumbnail.log")
    from PIL import Image
    with Image.open(thumbnail) as image:
        info["width"], info["height"] = image.size
    width, height = info["width"], info["height"]
    side = min(width, height)
    state = {"engine": ENGINE_VERSION, "source": str(source), "source_hash": file_hash(source), "media": info}
    plan = {"title": source.stem, "map_position": "both", "visual_style": "handwritten",
            "settings": {"width": 720, "height": 1280, "fps": 25, "intro_seconds": 6, "outro_seconds": 8, "write_seconds": 2.4, "render_subtitles": False},
            "crop": {"x": (width - side) / (2 * width), "y": (height - side) / (2 * height), "w": side / width, "h": side / height},
            "cuts": [], "delete_ids": [], "gains": [], "chapters": [], "points": []}
    write_json(job / "job.json", state)
    write_json(job / "plan.json", plan)
    print(json.dumps({"job": str(job), "media": info, "next": "transcribe"}, ensure_ascii=False))


def state_for(job, verify_source=False):
    state = read_json(job / "job.json")
    source = Path(state["source"])
    require(source.is_file(), "原视频路径不可用，请恢复原视频位置。")
    if verify_source:
        require(file_hash(source) == state["source_hash"], "原视频内容已改变，请建立新任务，避免时间戳错配。")
    return state


def normalize_transcript(data, duration):
    if "transcripts" in data:
        require(len(data["transcripts"]) == 1, "请先选定一条说话人音轨的转写再导入。")
        source_segments = data["transcripts"][0]["sentences"]
        factor = 0.001
    else:
        source_segments = data.get("segments", [])
        factor = 1
    result = []
    previous_start = -1
    for index, raw in enumerate(source_segments, 1):
        start = float(raw.get("start", raw.get("begin_time", 0))) * factor
        end = float(raw.get("end", raw.get("end_time", 0))) * factor
        require(0 <= start < end <= duration + 0.3 and start >= previous_start, "转写含倒序、越界或空时长。")
        sid = f"s{index:05d}"
        words = []
        word_start = start - 0.01
        for word_index, word in enumerate(raw.get("words", []), 1):
            ws = float(word.get("start", word.get("begin_time", 0))) * factor
            we = float(word.get("end", word.get("end_time", 0))) * factor
            # Some ASR punctuation tokens have zero duration and cannot be cut independently.
            if we <= ws:
                continue
            require(start - 0.15 <= ws < we <= end + 0.15 and ws >= word_start, "词级时间戳不在原句内或顺序异常。")
            words.append({"id": f"{sid}.w{word_index:04d}", "start": ws, "end": we,
                          "text": str(word.get("word", word.get("text", ""))) + str(word.get("punctuation", ""))})
            word_start = ws
        result.append({"id": sid, "start": start, "end": min(end, duration), "text": str(raw["text"]).strip(), "words": words})
        previous_start = start
    require(result, "没有识别到口播，请检查音轨和音量。")
    return {"segments": result}


def master_video(job, state, fps):
    """Produce one shared source clock for ASR, cutting and avatar rendering."""
    info = state["media"]
    key = digest({"engine": ENGINE_VERSION, "source": state["source_hash"], "audio": info["audio_index"], "fps": fps})[:16]
    target = job / "work" / f"master-{key}.mp4"
    if target.exists():
        return target
    width = min(1920, info["width"])
    height = round(info["height"] * width / info["width"] / 2) * 2
    if height > 1920:
        width = round(width * 1920 / height / 2) * 2
        height = 1920
    width = max(2, width // 2 * 2)
    temporary = target.with_name(target.stem + ".partial.mp4")
    run_media(["-copyts", "-start_at_zero", "-i", state["source"], "-map", f"0:{info['video_index']}",
               "-map", f"0:{info['audio_index']}", "-vf", f"scale={width}:{height},setsar=1,fps={fps}",
               "-af", "aresample=async=1:first_pts=0,apad", "-t", info["duration"], "-c:v", "libx264",
               "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000", "-ac", "2", temporary], job / "work/normalize.log")
    probe(temporary)
    os.replace(temporary, target)
    return target


def transcribe(args, job):
    state = state_for(job, True)
    require(not (job / "transcript.json").exists(), "已有转写。为保护已编辑内容，重新转写请建立新任务。")
    from faster_whisper import WhisperModel
    master = master_video(job, state, 25)
    audio = job / "work/speech.wav"
    run_media(["-i", master, "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", audio], job / "work/audio.log")
    print(f"加载模型 {args.model}，首次使用会下载到 {RUNTIME / 'models'}", flush=True)
    local_model = RUNTIME / "models" / args.model
    model_name = str(local_model) if (local_model / "model.bin").is_file() else args.model
    model = WhisperModel(model_name, device=args.device, compute_type=args.compute_type, download_root=str(RUNTIME / "models"))
    segments, info = model.transcribe(str(audio), language=args.language, word_timestamps=True, vad_filter=True)
    raw = {"segments": []}
    for segment in segments:
        raw["segments"].append({"start": segment.start, "end": segment.end, "text": segment.text,
                                "words": [{"start": word.start, "end": word.end, "word": word.word} for word in segment.words or []]})
        print(f"{clock(segment.end)} {segment.text}", flush=True)
    transcript = normalize_transcript(raw, state["media"]["duration"])
    transcript["asr"] = {"provider": "faster-whisper", "model": args.model, "language": info.language, "clock": "normalized-master"}
    write_json(job / "transcript.json", transcript)
    suggest_pauses(job, transcript)
    print("转写完成。请由 Codex 编辑 plan.json，再生成两份确认稿。")


def suggest_pauses(job, transcript):
    plan = read_json(job / "plan.json")
    if plan["cuts"]:
        return
    segments = transcript["segments"]
    spoken = [word for segment in segments for word in (segment["words"] or [segment])]
    duration = read_json(job / "job.json")["media"]["duration"]
    boundaries = [{"end": 0}] + spoken + [{"start": duration}]
    for previous, current in zip(boundaries, boundaries[1:]):
        if current["start"] - previous["end"] > 1:
            plan["cuts"].append({"start": previous["end"] + 0.2, "end": current["start"] - 0.2,
                                 "reason": "句间长停顿候选，需回听确认", "kind": "pause"})
    write_json(job / "plan.json", plan)


def transcript_index(transcript):
    result = {}
    for segment in transcript["segments"]:
        result[segment["id"]] = segment
        for word in segment["words"]:
            result[word["id"]] = word
    return result


def merge_intervals(intervals):
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1] + 0.000001:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def kept_ranges(cuts, duration):
    kept = []
    cursor = 0
    for start, end in merge_intervals(cuts):
        if start > cursor:
            kept.append([cursor, start])
        cursor = end
    if cursor < duration:
        kept.append([cursor, duration])
    return kept


def intersect(start, end, ranges):
    return [[max(start, left), min(end, right)] for left, right in ranges if min(end, right) - max(start, left) > 0.000001]


def source_to_content(position, ranges):
    offset = 0
    for start, end in ranges:
        if start <= position < end:
            return offset + position - start
        offset += end - start
    raise ValueError("要点定位处于被删除的区间。")


def build_timeline(job):
    state = state_for(job)
    transcript = read_json(job / "transcript.json")
    plan = read_json(job / "plan.json")
    duration = state["media"]["duration"]
    lookup = transcript_index(transcript)
    require(plan["map_position"] in ("intro", "outro", "both"), "导图位置须为 intro、outro 或 both。")
    require(isinstance(plan["title"], str) and 0 < len(plan["title"]) <= 36, "主题请控制在 36 个字符以内。")
    settings = plan["settings"]
    require((settings["width"], settings["height"]) in ((1280, 720), (1920, 1080), (720, 1280), (1080, 1920)), "支持 720/1080 竖版和 720p/1080p 横版。")
    visual_style = plan.get("visual_style", "classic")
    require(visual_style in ("classic", "handwritten"), "画面样式须为 classic 或 handwritten。")
    require(visual_style == "handwritten" or settings["width"] > settings["height"], "竖版请采用 handwritten 样式。")
    require(0.4 <= settings.get("write_seconds", 2.4) <= 8, "每个要点的书写时长须在 0.4–8 秒之间。")
    require(isinstance(settings.get("render_subtitles", False), bool), "render_subtitles 须为布尔值。")
    require(isinstance(settings["fps"], int) and 15 <= settings["fps"] <= 60, "帧率须为 15–60 的整数。")
    for field in ("intro_seconds", "outro_seconds"):
        require(2 <= settings[field] <= 30, "导图每页停留时间须为 2–30 秒。")
    crop = plan["crop"]
    require(all(isinstance(crop[key], (float, int)) and math.isfinite(crop[key]) for key in ("x", "y", "w", "h")), "裁框参数无效。")
    require(0 <= crop["x"] < 1 and 0 <= crop["y"] < 1 and crop["w"] > 0 and crop["h"] > 0 and crop["x"] + crop["w"] <= 1.000001 and crop["y"] + crop["h"] <= 1.000001, "裁框超出画面。")
    cut_records = []
    for cut in plan["cuts"]:
        start, end = float(cut["start"]), float(cut["end"])
        require(0 <= start < end <= duration and bool(cut["reason"]), "删减区间越界或缺少理由。")
        cut_records.append({**cut, "start": start, "end": end})
    deleted_ids = set()
    for deletion in plan["delete_ids"]:
        require(deletion["ids"] and deletion["reason"], "按编号删除须包含编号和理由。")
        for identifier in deletion["ids"]:
            require(identifier in lookup, f"未知原句或词编号 {identifier}")
            item = lookup[identifier]
            # Keep 35 ms on each side of an isolated word to protect adjacent phonemes.
            padding = min(0.035, (item["end"] - item["start"]) / 4) if ".w" in identifier else 0
            cut_records.append({"start": item["start"] + padding, "end": item["end"] - padding,
                                "reason": deletion["reason"], "id": identifier, "kind": "speech"})
            deleted_ids.add(identifier)
    ranges = kept_ranges([(cut["start"], cut["end"]) for cut in cut_records], duration)
    fps = settings["fps"]
    # Quantize all boundaries once, preventing one rounding error per output fragment.
    def frame_time(value):
        return math.floor(value * fps + 0.5) / fps
    ranges = [[frame_time(start), min(duration, frame_time(end))] for start, end in ranges]
    ranges = [[start, end] for start, end in ranges if end - start >= 0.5 / fps]
    require(ranges and sum(end - start for start, end in ranges) > 0.25, "不能删除全部口播。")
    for gain in plan["gains"]:
        require(0 <= gain["start"] < gain["end"] <= duration and -60 <= gain["db"] <= 0 and gain["reason"], "降音量设置无效。")
    chapters = plan["chapters"]
    require(chapters and len(chapters) <= 12, "请填写 1–12 个章节；更多内容请拆成多集。")
    chapter_ids = [chapter["id"] for chapter in chapters]
    require(len(chapter_ids) == len(set(chapter_ids)), "章节编号重复。")
    require(all(0 < len(chapter["title"]) <= 24 for chapter in chapters), "章节名请控制在 24 字符以内。")
    require(plan["points"], "请先由 Codex 根据口播填入黄金要点。")
    point_ids = set()
    mapped = []
    previous = -1
    previous_chapter = -1
    chapter_counts = {}
    def retained_spans(identifier):
        if identifier in deleted_ids or identifier.split(".")[0] in deleted_ids:
            return []
        item = lookup[identifier]
        if item.get("words"):
            return [span for word in item["words"] if word["id"] not in deleted_ids
                    for span in intersect(word["start"], word["end"], ranges)]
        return intersect(item["start"], item["end"], ranges)
    for point in plan["points"]:
        require(point["id"] not in point_ids, "要点编号重复。")
        point_ids.add(point["id"])
        require(point["chapter_id"] in chapter_ids, "要点章节不存在。")
        chapter_index = chapter_ids.index(point["chapter_id"])
        require(chapter_index >= previous_chapter, "章节需按讲解顺序连续排列。")
        previous_chapter = chapter_index
        require(0 < len(point["title"]) <= 32 and len(point.get("detail", "")) <= 66, "要点标题最多 32 字符，说明最多 66 字符。")
        evidence = point["evidence_ids"]
        require(evidence and point["anchor_id"] in lookup, "要点必须有有效引用和触发编号。")
        for identifier in evidence:
            require(identifier in lookup, f"引用编号不存在 {identifier}")
            require(retained_spans(identifier), f"引用 {identifier} 已全部删除，请修订要点。")
        available = retained_spans(point["anchor_id"])
        if not available:
            available = retained_spans(evidence[0])
        anchor_time = available[0][0]
        content_time = source_to_content(anchor_time, ranges)
        require(content_time > previous + 0.01, "要点出点重叠或倒序，请检查原句编号。")
        previous = content_time
        count = chapter_counts.get(point["chapter_id"], 0)
        chapter_counts[point["chapter_id"]] = count + 1
        mapped.append({**point, "source_time": anchor_time, "content_time": content_time, "page": count // 4})
    require(set(chapter_counts) == set(chapter_ids), "每个章节至少要有一个黄金要点。")
    for index, point in enumerate(mapped):
        if point.get("link_from"):
            linked = next((candidate for candidate in mapped[:index] if candidate["id"] == point["link_from"]), None)
            require(linked is not None and linked["chapter_id"] == point["chapter_id"] and linked["page"] == point["page"], "箭头须连接同一页已出现的要点。")
            require(index > 0 and point["link_from"] == mapped[index-1]["id"], "首版书写箭头连接同页相邻要点。")
        gap = mapped[index+1]["content_time"] - point["content_time"] if index+1 < len(mapped) else sum(b-a for a, b in ranges) - point["content_time"]
        point["write_seconds"] = min(settings.get("write_seconds", 2.4), max(0.1, gap * 0.85))
    timeline = {"keep": ranges, "cuts": cut_records, "points": mapped,
                "deleted_ids": sorted(deleted_ids), "content_duration": sum(b-a for a, b in ranges)}
    from mindmap import map_tree
    map_tree(plan, timeline)
    return state, transcript, plan, timeline


def input_hash(job):
    from handwriting import hand_font
    implementation = [file_hash(Path(__file__).with_name(name)) for name in ("skill.py", "visuals.py", "handwriting.py", "mindmap.py")]
    implementation.append(file_hash(hand_font(32).path))
    return digest({"engine": ENGINE_VERSION, "implementation": implementation, "job": read_json(job / "job.json"),
                   "transcript": read_json(job / "transcript.json"), "plan": read_json(job / "plan.json")})


def review_task(args, job):
    from visuals import create_visuals
    state, transcript, plan, timeline = build_timeline(job)
    outputs = job / "deliverables"
    outputs.mkdir(exist_ok=True)
    images = create_visuals(job, state, plan, timeline)
    version = input_hash(job)
    a = [f"# {plan['title']} · 可剪辑口播稿", f"\n稿件版本 `{version[:16]}`", "\n每段时间均指原视频。以下为拟保留口播，删减清单附在文末。",
         f"\n原片 {clock(state['media']['duration'])}，拟保留 {clock(timeline['content_duration'])}，拟缩短 {clock(state['media']['duration'] - timeline['content_duration'])}。"]
    warnings = []
    for segment in transcript["segments"]:
        spans = intersect(segment["start"], segment["end"], timeline["keep"])
        if not spans:
            continue
        text = segment["text"]
        if segment["words"]:
            kept_words = []
            for word in segment["words"]:
                if word["id"] in timeline["deleted_ids"] or segment["id"] in timeline["deleted_ids"]:
                    continue
                if any(left <= (word["start"] + word["end"]) / 2 < right for left, right in timeline["keep"]):
                    kept_words.append(word["text"])
                elif intersect(word["start"], word["end"], timeline["keep"]):
                    warnings.append(f"{word['id']} 的剪点靠近发音，请回听 {clock(word['start'])}。")
            text = "".join(kept_words).strip()
        elif sum(end - start for start, end in spans) < segment["end"] - segment["start"] - 0.02:
            warnings.append(f"{segment['id']} 缺少词级时间戳，部分句内删减需回听核对。")
        if text:
            a.append(f"\n**{segment['id']} · {clock(segment['start'])}–{clock(segment['end'])}**\n\n{text}")
    a.append("\n## 拟删区间与理由\n")
    for cut in timeline["cuts"]:
        a.append(f"- {clock(cut['start'])}–{clock(cut['end'])} · {cut['reason']}")
    if not timeline["cuts"]:
        a.append("当前没有拟删区间。")
    a.append("\n## 局部降音量\n")
    for gain in plan["gains"]:
        a.append(f"- {clock(gain['start'])}–{clock(gain['end'])} · {gain['db']} dB · {gain['reason']}")
    if not plan["gains"]:
        a.append("当前没有局部降音量设置。")
    if warnings:
        a.extend(["\n## 需要回听的切点\n", *[f"- {warning}" for warning in warnings]])
    atomic_text(outputs / "A-可剪辑口播稿.md", "\n".join(a) + "\n")
    placement = {"both": "片头与片尾", "intro": "片头", "outro": "片尾"}[plan["map_position"]]
    b = [f"# {plan['title']} · 黄金要点与思维导图", f"\n稿件版本 `{version[:16]}`", f"\n导图位置拟选 **{placement}**。片头简览一级主题，片尾回顾二级要点。",
         f"\n片头共 {len(images['intro'])} 页，每页 {plan['settings']['intro_seconds']} 秒；片尾共 {len(images['maps']) - len(images['intro'])} 页，每页 {plan['settings']['outro_seconds']} 秒。按所选位置插入。",
         f"\n画幅 {plan['settings']['width']} × {plan['settings']['height']}，{plan['settings']['fps']} fps。", "\n## 章节与黄金要点\n"]
    if plan.get("visual_style") == "handwritten":
        caption_note = "字幕区留白，由用户后期添加字幕。" if not plan["settings"].get("render_subtitles", False) else "根据保留口播合成字幕。"
        b.insert(-1, "\n画面采用白底黑色手写效果，文字逐字描绘，方框和已确认关系的箭头依次画出；下方为蓝色发光边框的圆形讲者。" + caption_note)
    lookup = transcript_index(transcript)
    for chapter in plan["chapters"]:
        b.append(f"\n### {chapter['title']}\n")
        for point in timeline["points"]:
            if point["chapter_id"] != chapter["id"]:
                continue
            b.append(f"- **{point['id']} · {point['title']}** — {point.get('detail', '')}")
            b.append(f"  - 原片出点 {clock(point['source_time'])}，对应触发编号 `{point['anchor_id']}`")
            if plan.get("visual_style") == "handwritten":
                b.append(f"  - 书写约 {point['write_seconds']:.2f} 秒；前置连线 {point.get('link_from') or '无'}")
            for identifier in point["evidence_ids"]:
                original = lookup[identifier]
                b.append(f"  - 原句依据 `{identifier}` · {clock(original['start'])} · {original['text']}")
    from mindmap import map_tree
    b.append("\n## 思维导图大纲\n\n中心主题 → 一级分支 → 二级要点，最多两级分支。\n")
    for branch in map_tree(plan, timeline):
        b.append(f"- **{branch['title']}**")
        for leaf in branch["leaves"]:
            b.append(f"  - {leaf['text']} · 对应黄金要点 {', '.join(leaf['point_ids'])}")
    b.append("\n## 思维导图预览\n")
    for path in images["maps"]:
        b.append(f"\n![思维导图]({path.name})\n")
    b.append("\n## 白板版式预览\n\n![白板版式](board-preview.png)\n")
    b.append("\n## 讲者裁框预览\n\n![圆形讲者](crop-preview.png)\n")
    atomic_text(outputs / "B-黄金要点与思维导图.md", "\n".join(b) + "\n")
    files = [outputs / "A-可剪辑口播稿.md", outputs / "B-黄金要点与思维导图.md", *images["maps"], outputs / "crop-preview.png", outputs / "board-preview.png"]
    bundle = {str(path.relative_to(job)): file_hash(path) for path in files}
    write_json(job / "review.json", {"version": version, "bundle": bundle, "warnings": warnings})
    print(json.dumps({"state": "awaiting_confirmation", "version": version[:16], "map_position": plan["map_position"], "files": [str(path) for path in files], "warnings": warnings}, ensure_ascii=False, indent=2))


def verified_review(job):
    require((job / "review.json").exists(), "尚未生成两份确认稿，请先运行 review。")
    record = read_json(job / "review.json")
    require(record["version"] == input_hash(job), "计划或转写已变更，请重新送审。")
    for relative, fingerprint in record["bundle"].items():
        path = job / relative
        require(path.is_file() and file_hash(path) == fingerprint, "确认稿或预览文件已修改，请同步计划后重新送审。")
    return record


def approve(args, job):
    record = verified_review(job)
    require(args.version in (record["version"], record["version"][:16]), "确认版本与当前送审版不同。")
    require(args.statement.strip(), "需要原样记录用户确认的话。")
    write_json(job / "approval.json", {"version": record["version"], "bundle_hash": digest(record["bundle"]), "statement": args.statement})
    print("已记录当前版本确认，可进入剪辑。")


def verified_approval(job):
    record = verified_review(job)
    require((job / "approval.json").exists(), "两份确认稿尚未获用户确认，禁止剪辑。")
    approval = read_json(job / "approval.json")
    require(approval["version"] == record["version"] and approval["bundle_hash"] == digest(record["bundle"]), "当前版本没有有效确认，请重新送审并记录用户确认。")
    return record


def encoder_args(settings):
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-r", settings["fps"], "-c:a", "aac", "-ar", "48000", "-ac", "2", "-video_track_timescale", "12800"]


def render_task(args, job):
    from visuals import create_visuals, draw_board
    from handwriting import is_handwritten, speaker_layout, subtitle_cues, animate_background
    record = verified_approval(job)
    state, transcript, plan, timeline = build_timeline(job)
    state_for(job, True)
    settings = plan["settings"]
    fps = settings["fps"]
    version = record["version"][:16]
    cache = job / "work" / version
    cache.mkdir(exist_ok=True)
    master = master_video(job, state, fps)
    info = probe(master)
    images = create_visuals(job, state, plan, timeline, cache)
    from PIL import Image, ImageDraw
    size, avatar_x, avatar_y = speaker_layout(plan)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((1, 1, size - 2, size - 2), fill=255)
    mask_path = cache / "circle.png"
    mask.save(mask_path)
    width, height = settings["width"], settings["height"]
    crop = plan["crop"]
    cw = max(2, round(crop["w"] * info["width"]) // 2 * 2)
    ch = max(2, round(crop["h"] * info["height"]) // 2 * 2)
    cx = min(info["width"] - cw, round(crop["x"] * info["width"]) // 2 * 2)
    cy = min(info["height"] - ch, round(crop["y"] * info["height"]) // 2 * 2)
    # Square crop inside the requested rectangle preserves face proportions.
    side = min(cw, ch)
    cx += (cw - side) // 2
    cy += (ch - side) // 2
    clips = []
    actual_clock = 0
    part_number = 0

    def append_clip(path, frame_count):
        nonlocal actual_clock
        clips.append(path)
        actual_clock += frame_count / fps

    def still_clip(path, seconds, label):
        target = cache / f"{label}.mp4"
        frames = round(seconds * fps)
        if not target.exists():
            temporary = target.with_name(target.stem + ".partial.mp4")
            run_media(["-loop", "1", "-framerate", fps, "-i", path, "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                       "-map", "0:v", "-map", "1:a", "-t", frames / fps, *encoder_args(settings), temporary], cache / f"{label}.log")
            os.replace(temporary, target)
        append_clip(target, frames)

    if plan["map_position"] in ("intro", "both"):
        for index, path in enumerate(images["intro"]):
            still_clip(path, settings["intro_seconds"], f"intro-{index}")
    intro_duration = actual_clock
    events = timeline["points"]
    captions = subtitle_cues(transcript, timeline, height > width) if is_handwritten(plan) and settings.get("render_subtitles", False) else []
    cumulative = 0
    point_output_times = {}
    for keep_start, keep_end in timeline["keep"]:
        boundaries = [keep_start] + [point["source_time"] for point in events if keep_start < point["source_time"] < keep_end] + [keep_end]
        for source_start, source_end in zip(boundaries, boundaries[1:]):
            content_time = cumulative + source_start - keep_start
            active = [point for point in events if point["content_time"] <= content_time + 0.00001]
            current = active[-1] if active else None
            first_frame = math.floor(source_start * fps + 0.5)
            last_frame = math.floor(source_end * fps + 0.5)
            frames = last_frame - first_frame
            require(frames > 0, "相邻要点或切点间隔小于一帧，请合并后重新送审。")
            source_start = first_frame / fps
            requested_duration = frames / fps
            part_number += 1
            target = cache / f"part-{part_number:05d}.mp4"
            board = cache / f"board-{part_number:05d}.png"
            draw_board(plan, timeline, current, board)
            if current and current["id"] not in point_output_times:
                point_output_times[current["id"]] = actual_clock
            if not target.exists():
                if is_handwritten(plan):
                    animated = cache / f"background-{part_number:05d}.mp4"
                    if not animated.exists():
                        animate_background(plan, timeline, current, content_time, source_start, frames, captions, animated, ffmpeg(), cache / f"background-{part_number:05d}.log")
                    background_input = ["-i", animated]
                else:
                    background_input = ["-loop", "1", "-framerate", fps, "-i", board]
                temporary = target.with_name(target.stem + ".partial.mp4")
                video_filter = (f"[0:v]crop={side}:{side}:{cx}:{cy},scale={size}:{size},setsar=1,format=rgba[face];"
                                f"[face][2:v]alphamerge[round];[1:v][round]overlay={avatar_x}:{avatar_y}:shortest=1,format=yuv420p[v]")
                audio_filters = []
                for gain in plan["gains"]:
                    left = max(0, gain["start"] - source_start)
                    right = min(requested_duration, gain["end"] - source_start)
                    if right > left:
                        audio_filters.append(f"volume={gain['db']}dB:enable='between(t,{left:.6f},{right:.6f})'")
                fade = min(0.008, requested_duration / 5)
                audio_filters.extend([f"afade=t=in:d={fade:.6f}", f"afade=t=out:st={max(0, frames/fps-fade):.6f}:d={fade:.6f}", "apad"])
                run_media(["-ss", f"{source_start:.6f}", "-i", master, *background_input,
                           "-loop", "1", "-framerate", fps, "-i", mask_path, "-filter_complex_threads", "1", "-filter_complex", video_filter,
                           "-map", "[v]", "-map", "0:a:0", "-af", ",".join(audio_filters), "-t", f"{frames/fps:.6f}",
                           *encoder_args(settings), temporary], cache / f"part-{part_number:05d}.log")
                os.replace(temporary, target)
            append_clip(target, frames)
        cumulative += keep_end - keep_start
    if plan["map_position"] in ("outro", "both"):
        for index, path in enumerate(images["maps"]):
            still_clip(path, settings["outro_seconds"], f"outro-{index}")
    concat_file = cache / "concat.txt"
    # The list contains only internally generated ASCII basenames, and runs within cache.
    atomic_text(concat_file, "\n".join(f"file '{path.name}'" for path in clips) + "\n")
    target = job / "deliverables" / f"白板教程-{version}.mp4"
    temporary = target.with_name(target.stem + ".partial.mp4")
    # Re-encode the joined audio to avoid per-segment AAC priming gaps.
    run_media(["-f", "concat", "-safe", "1", "-i", concat_file, "-c:v", "copy", "-af", "aresample=async=1:first_pts=0",
               "-c:a", "aac", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", temporary], cache / "join.log")
    result = probe(temporary)
    require(result["audio_index"] is not None and abs(result["duration"] - actual_clock) < max(0.3, len(clips) * 0.01), "导出音轨或时长异常，请检查 join.log。")
    require(input_hash(job) == record["version"], "处理中稿件已变动，成片暂不发布，请重新确认。")
    os.replace(temporary, target)
    event_rows = [{"id": point["id"], "title": point["title"], "source_time": point["source_time"],
                   "output_time": point_output_times.get(point["id"]), "chapter_id": point["chapter_id"]} for point in events]
    require(all(row["output_time"] is not None for row in event_rows), "有要点未进入成片，请检查剪点边界。")
    delivery = {"version": record["version"], "path": str(target), "duration": result["duration"], "intro_duration": intro_duration,
                "expected_duration": actual_clock, "points": event_rows, "file_hash": file_hash(target), "segment_count": len(clips)}
    write_json(job / "delivery.json", delivery)
    write_json(job / "deliverables/要点时间表.json", delivery)
    import csv
    with (job / "deliverables/要点时间表.csv").open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(["要点编号", "要点", "原片时间", "成片时间"])
        writer.writerows([row["id"], row["title"], clock(row["source_time"]), clock(row["output_time"])] for row in event_rows)
    print(json.dumps({"state": "rendered_needs_av_review", "output": str(target), "duration": result["duration"], "next": "qc"}, ensure_ascii=False))


def qc_task(args, job):
    verified_approval(job)
    delivery = read_json(job / "delivery.json")
    require(delivery["version"] == input_hash(job), "成片对应旧版本，请确认新版并重新渲染。")
    target = Path(delivery["path"])
    require(file_hash(target) == delivery["file_hash"], "成片文件发生变化，请重新渲染。")
    run_media(["-v", "error", "-xerror", "-i", target, "-map", "0:v", "-map", "0:a", "-f", "null", "-"], job / "work/decode-qc.log")
    duration = delivery["duration"]
    samples = {0.1, max(0.1, duration - 0.2), duration / 2}
    samples.update(min(duration - 0.1, row["output_time"] + 0.15) for row in delivery["points"])
    paths = []
    for index, position in enumerate(sorted(samples)):
        path = job / "deliverables" / f"qc-{index + 1:03d}.png"
        run_media(["-ss", position, "-i", target, "-frames:v", "1", path], job / "work" / f"qc-{index + 1:03d}.log")
        paths.append(str(path))
    report = {"decode": "passed", "duration": duration, "snapshots": paths,
              "human_checks_pending": ["核对要点及导图语义", "查看抽帧中的裁框与排版", "试听剪口自然度及检查口型"]}
    write_json(job / "deliverables/自动检查报告.json", report)
    print(json.dumps(report, ensure_ascii=False, indent=2))


def status_task(job):
    if not (job / "job.json").exists():
        print("尚未导入视频。")
        return
    status = {"job": str(job), "state": "needs_transcription"}
    if (job / "transcript.json").exists():
        status["state"] = "needs_plan_or_review"
    if (job / "review.json").exists():
        try:
            verified_review(job)
            status["state"] = "awaiting_confirmation"
            verified_approval(job)
            status["state"] = "approved"
        except ValueError as error:
            status["detail"] = str(error)
        if (job / "delivery.json").exists():
            delivery = read_json(job / "delivery.json")
            if delivery["version"] == input_hash(job) and status["state"] == "approved":
                status["state"] = "rendered_needs_av_review"
                status["output"] = delivery["path"]
    print(json.dumps(status, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description="白板教程视频制作 skill 本地处理引擎")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor")
    for command in ("init", "transcribe", "import-transcript", "review", "approve", "render", "qc", "status"):
        subparser = commands.add_parser(command)
        subparser.add_argument("--job", required=True)
        if command == "init":
            subparser.add_argument("--video", required=True)
            subparser.add_argument("--audio-index", type=int)
        elif command == "transcribe":
            subparser.add_argument("--model", default="small")
            subparser.add_argument("--language", default="zh")
            subparser.add_argument("--device", default="cpu")
            subparser.add_argument("--compute-type", default="int8")
        elif command == "import-transcript":
            subparser.add_argument("--file", required=True)
        elif command == "approve":
            subparser.add_argument("--version", required=True)
            subparser.add_argument("--statement", required=True)
    args = parser.parse_args()
    if args.command == "doctor":
        print(json.dumps({"engine": ENGINE_VERSION, "python": sys.executable, "runtime": str(RUNTIME), "ffmpeg": ffmpeg(),
                          "packages": {name: importlib.util.find_spec(name) is not None for name in ("PIL", "av", "faster_whisper")}}, ensure_ascii=False, indent=2))
        return
    job = Path(args.job).resolve()
    with task_lock(job):
        if args.command == "status":
            status_task(job)
        elif args.command == "init":
            init_task(args, job)
        elif args.command == "transcribe":
            transcribe(args, job)
        elif args.command == "import-transcript":
            state = state_for(job, True)
            require(not (job / "transcript.json").exists(), "已有转写，请建立新任务以保护编辑内容。")
            transcript = normalize_transcript(read_json(args.file), state["media"]["duration"])
            write_json(job / "transcript.json", transcript)
            suggest_pauses(job, transcript)
            print("已导入带时间戳转写，请编辑 plan.json。")
        else:
            {"review": review_task, "approve": approve, "render": render_task, "qc": qc_task}[args.command](args, job)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, FileNotFoundError, ImportError, KeyError, TypeError) as error:
        print(f"处理未完成：{error}", file=sys.stderr)
        sys.exit(2)
