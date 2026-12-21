# -*- coding: utf-8 -*-
"""
剪映底层素材结构模板。
新建 segment 时需要附带这些 companion material 引用。
"""
from .utils import gen_id


def default_speed(mode: int = 0, speed: float = 1.0) -> dict:
    return {
        "curve_speed": None,
        "id": gen_id(),
        "mode": mode,
        "speed": speed,
        "type": "speed",
    }


def default_canvas() -> dict:
    return {
        "album_image": "",
        "blur": 0.0,
        "color": "",
        "id": gen_id(),
        "image": "",
        "image_id": "",
        "image_name": "",
        "source_platform": 0,
        "team_id": "",
        "type": "canvas_color",
    }


def default_sound_channel() -> dict:
    return {
        "audio_channel_mapping": 0,
        "id": gen_id(),
        "is_config_open": False,
        "type": "none",
    }


def default_vocal_sep() -> dict:
    return {
        "choice": 0,
        "id": gen_id(),
        "production_path": "",
        "time_range": None,
        "type": "vocal_separation",
    }


# 模板 factory → materials key 的映射
TEMPLATE_KEY_MAP = {
    "speed": "speeds",
    "canvas_color": "canvases",
    "none": "sound_channel_mappings",
    "vocal_separation": "vocal_separations",
}
