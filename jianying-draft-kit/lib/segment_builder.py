# -*- coding: utf-8 -*-
"""
视频 segment 构建工具。
消除各脚本中重复的 companion materials 创建和 segment 结构初始化。
"""
from .utils import gen_id, sec_to_us
from .templates import default_speed, default_canvas, default_sound_channel, default_vocal_sep


def add_companion_materials(materials):
    """创建4个配套素材，返回 [speed_id, canvas_id, sound_channel_id, vocal_sep_id]"""
    factories = [
        (default_speed, "speeds"),
        (default_canvas, "canvases"),
        (default_sound_channel, "sound_channel_mappings"),
        (default_vocal_sep, "vocal_separations"),
    ]
    refs = []
    for factory, key in factories:
        obj = factory()
        refs.append(obj["id"])
        materials.setdefault(key, []).append(obj)
    return refs


def build_video_segment(material_id, refs, tgt_start, tgt_dur,
                        src_start=0.0, src_dur=None, volume=1.0):
    """构建标准 video segment dict（flag=2 轨道用）"""
    if src_dur is None:
        src_dur = tgt_dur
    return {
        "id": gen_id(), "material_id": material_id,
        "render_index": 0, "track_attribute": 0, "track_render_index": 0,
        "caption_info": None, "cartoon": False,
        "clip": {
            "alpha": 1.0, "flip": {"horizontal": False, "vertical": False},
            "rotation": 0.0, "scale": {"x": 1.0, "y": 1.0},
            "transform": {"x": 0.0, "y": 0.0},
        },
        "common_keyframes": [], "enable_adjust": True,
        "enable_color_correct_adjust": False, "enable_color_curves": True,
        "enable_color_match_adjust": False, "enable_color_wheels": True,
        "enable_lut": True, "enable_smart_color_adjust": False,
        "extra_material_refs": refs, "group_id": "",
        "hdr_settings": {"intensity": 1.0, "mode": 1, "nits": 1000},
        "intensifies_audio": False, "is_placeholder": False, "is_tone_modify": False,
        "keyframe_refs": [], "last_nonzero_volume": 1.0,
        "responsive_layout": {
            "enable": False, "horizontal_pos_layout": 0, "size_layout": 0,
            "target_follow": "", "vertical_pos_layout": 0,
        },
        "reverse": False,
        "source_timerange": {"start": sec_to_us(src_start), "duration": sec_to_us(src_dur)},
        "speed": 1.0,
        "target_timerange": {"start": sec_to_us(tgt_start), "duration": sec_to_us(tgt_dur)},
        "template_id": "", "template_scene": "default",
        "uniform_scale": {"on": True, "value": 1.0},
        "visible": True, "volume": volume,
    }


def new_flag2_track():
    """创建标准 flag=2 视频轨道"""
    from .utils import gen_id
    return {
        "id": gen_id(), "type": "video", "attribute": 0, "flag": 2,
        "segments": [], "is_default_name": True, "name": "",
    }


def recalc_duration(draft):
    """重算项目时长"""
    max_end = 0
    for t in draft.tracks:
        for s in t.get("segments", []):
            tr = s.get("target_timerange", {})
            e = tr.get("start", 0) + tr.get("duration", 0)
            if e > max_end:
                max_end = e
    draft.duration = max_end
