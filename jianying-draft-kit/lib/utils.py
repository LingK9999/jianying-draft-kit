# -*- coding: utf-8 -*-
"""
零依赖工具函数。
所有脚本都能用，不依赖 Draft 类。
"""
import os
import re
import json
import shutil
import tempfile
import uuid
from pathlib import Path


def gen_id() -> str:
    """生成剪映格式的 UUID（大写，无连字符）"""
    return str(uuid.uuid4()).upper()


def us_to_sec(us: int) -> float:
    """微秒 → 秒"""
    return us / 1_000_000


def sec_to_us(s: float) -> int:
    """秒 → 微秒"""
    return int(round(s * 1_000_000))


def extract_text_content(raw: str) -> str:
    """从剪映字幕 material 的 content 字段提取纯文本。

    兼容两种格式：
    1. JSON 格式 — '{"text":"你好"}' → "你好"
    2. HTML 格式 — '<font color="...">你好</font>' → "你好"
    3. 纯文本 — '你好' → "你好"
    """
    if not raw:
        return ""
    if raw.startswith("{"):
        try:
            return json.loads(raw).get("text", "")
        except (json.JSONDecodeError, KeyError):
            pass
    return re.sub(r"<[^>]+>", "", raw).strip()


def to_ascii_temp_path(video_path):
    """中文路径 → 临时 ASCII 路径（ffmpeg/av 库兼容）。

    返回 (临时路径, 清理标记)。如果原路径已是 ASCII，返回 (原路径, None)。
    """
    video_path = Path(video_path)
    if all(ord(c) < 128 for c in str(video_path)):
        return video_path, None
    fd, tmp_path = tempfile.mkstemp(suffix=video_path.suffix)
    os.close(fd)
    tmp = Path(tmp_path)
    shutil.copy2(video_path, tmp)
    return tmp, tmp


def ffprobe_duration(video_path):
    """用 ffprobe 获取视频时长（秒）。

    返回 float 秒数。ffprobe 不在 PATH 中时抛出 RuntimeError。
    """
    import subprocess
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(video_path),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if result.returncode != 0:
            raise RuntimeError(f"ffprobe 失败 (返回码 {result.returncode}): {result.stderr.strip()}")
        val = float(result.stdout.strip())
        if val <= 0:
            raise ValueError(f"视频时长为 {val}")
        return val
    except FileNotFoundError:
        raise RuntimeError("ffprobe 未找到，请确认 FFmpeg 已安装并在 PATH 中")


def format_timestamp(seconds):
    """秒 → MM:SS 格式"""
    m = int(seconds // 60)
    s = int(seconds % 60)
    return "{:02d}:{:02d}".format(m, s)


def parse_srt_time(t):
    """SRT 时间格式 HH:MM:SS,mmm → 秒"""
    t = t.strip().replace(",", ".")
    parts = t.split(":")
    return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])


def parse_srt_file(path):
    """读取标准 SRT 文件，返回 {行号: {"start": float, "end": float, "text": str}} 的映射。"""
    with open(path, "r", encoding="utf-8") as f:
        lines = f.readlines()
    srt_map = {}
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.isdigit():
            seq = int(line)
            if i + 1 < len(lines):
                time_line = lines[i + 1].strip()
                if "-->" in time_line:
                    parts = time_line.split("-->")
                    if len(parts) == 2:
                        start = parse_srt_time(parts[0])
                        end = parse_srt_time(parts[1])
                        text = lines[i + 2].strip() if i + 2 < len(lines) else ""
                        srt_map[seq] = {"start": start, "end": end, "text": text}
                        i += 3
                        while i < len(lines) and lines[i].strip() == "":
                            i += 1
                        continue
        i += 1
    return srt_map
