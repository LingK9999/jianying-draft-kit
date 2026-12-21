# -*- coding: utf-8 -*-
"""
剪映专业版草稿操作库。实测范围见 references/operations.md。

约定
- 只操作纯 dict（`lib.draft_io.Draft(...).data`），不碰文件、不加解密：读写一律走 `lib.Draft`。
- 时间单位微秒。位置用像素：画布中心为原点，x 正=右，y 正=上（与面板"位置"同向，面板显示值=像素×2）。
- `seg` 参数可以传段 dict，也可以传段 id（唯一前缀 >= 6 位即可）。
- 对外优先用 lib.execute 批量提交。Draft.save 自动检查占用、备份并核对写入。
"""
import copy
import math
import os
import uuid

US = 1000000


def new_id():
    return str(uuid.uuid4()).upper()


def us(sec):
    """秒 → 微秒。"""
    return int(round(sec * US))


# ---------------------------------------------------------------- 定位与索引
def canvas_size(d):
    """(宽, 高) 像素。"""
    c = d.get("canvas_config") or {}
    return int(c.get("width", 1080)), int(c.get("height", 1920))


def fps(d):
    """帧率（不写 fps 键 = 30）。"""
    return float(d.get("fps") or 30.0)


def _seg(d, seg):
    """段 dict 原样返回；段 id 则按唯一前缀查找。"""
    if isinstance(seg, dict):
        return seg
    key = str(seg)
    if len(key) < 6:
        raise ValueError("片段 id 前缀太短: %r" % seg)
    hit = [s for t in d.get("tracks", []) for s in t.get("segments", []) if str(s.get("id", "")).startswith(key)]
    if len(hit) != 1:
        raise KeyError("片段 %s 匹配到 %d 个（需要唯一）" % (key, len(hit)))
    return hit[0]


def find_segment(d, seg):
    """返回 (轨道, 段)。"""
    s = _seg(d, seg)
    for t in d.get("tracks", []):
        for x in t.get("segments", []):
            if x is s:
                return t, s
    raise KeyError("段不在任何轨道上")


def track_state(d, track):
    """{'mute': bool, 'hide': bool, 'lock': bool}。track 可传轨道 dict / 轨道序号 / 该轨上的段。"""
    t = _track(d, track)
    a = int(t.get("attribute", 0) or 0)
    return {"mute": bool(a & 1), "hide": bool(a & 2), "lock": bool(a & 4)}


def set_track_state(d, track, mute=None, hide=None, lock=None):
    """轨道静音/隐藏/锁定（轨头三个图标）。attribute 位掩码：1=静音 2=隐藏 4=锁定；
    剪映会把它同步写到该轨每个段的 track_attribute，这里照做。不传的项保持不变。"""
    t = _track(d, track)
    a = int(t.get("attribute", 0) or 0)
    for bit, val in ((1, mute), (2, hide), (4, lock)):
        if val is None:
            continue
        a = (a | bit) if val else (a & ~bit)
    if a:
        t["attribute"] = a
    else:
        t.pop("attribute", None)
    for s in t.get("segments", []):
        if a:
            s["track_attribute"] = a
        else:
            s.pop("track_attribute", None)
    return a


def _track(d, track):
    if isinstance(track, dict):
        if "segments" in track:
            return track
        return find_segment(d, track)[0]
    if isinstance(track,str) and not track.isdecimal():
        hits=[t for t in d["tracks"] if t.get("id")==track or
              (len(track)>=6 and str(t.get("id","")).startswith(track))]
        if len(hits)!=1:
            raise KeyError("轨道 id 不存在或不唯一: %s" % track)
        return hits[0]
    if type(track) not in (str,int) or int(track)<0:
        raise ValueError("轨道编号须为非负整数或 id")
    return d["tracks"][int(track)]


_MAT_KIND = {"videos": "video", "photos": "video", "audios": "audio", "texts": "text", "stickers": "sticker", "video_effects":"effect"}


def segment_kind(d, seg, index=None):
    """段的功能类型：video / photo / audio / text / adjust / filter / lut / sticker…。
    看的是 material_id 指向的素材类别——"素材混排"工程里轨道 type 全是 mixed，只有这个可靠。"""
    hit = (mat_index(d) if index is None else index).get(_seg(d, seg).get("material_id"))
    if not hit:
        return "other"
    cat, m = hit
    if cat == "placeholders":
        return m.get("type") or "placeholder"  # 调节片段 = placeholders 里 type=adjust
    if cat == "effects":
        return m.get("type") or "effect"
    if cat == "videos":  # 图片素材也放在 videos 里，靠 type 区分
        return m.get("type") or "video"
    return _MAT_KIND.get(cat, cat)


def track_kind(d, track):
    """轨道的功能类型。非 mixed 轨就是 type；mixed 轨按第一个段的素材推断（空轨返回 "mixed"）。
    图片段和视频段在剪映里是同一种轨，这里都算 video。"""
    if track.get("type") != "mixed" or not track.get("segments"):
        return track.get("type")
    kind = segment_kind(d, track["segments"][0])
    return "video" if kind == "photo" else kind


def tracks_of(d, type_=None):
    """按功能类型取轨：video / audio / text / adjust / filter…。"素材混排"工程的轨道 type 是 mixed，按段素材判断。"""
    return [t for t in d.get("tracks", []) if type_ is None or t.get("type") == type_ or track_kind(d, t) == type_]


def segment_at(d, time_us, track=None):
    """时间线 time_us 时刻上的片段。track=None 时依次找：主轨(第一条视频轨)→其它视频轨→任何轨。没有返回 None。"""
    t = int(time_us)
    pools = [(_track(d, track),)] if track is not None else ([x for x in d.get("tracks", []) if track_kind(d, x) in ("video", "photo")],
                                                              d.get("tracks", []))
    for pool in pools:
        for tr in pool:
            for s in tr.get("segments", []):
                r = s.get("target_timerange") or {}
                if r.get("start", 0) <= t < r.get("start", 0) + r.get("duration", 0):
                    return s
    return None


def mat_index(d):
    """{素材id: (分类, 素材dict)}"""
    out = {}
    for cat, items in (d.get("materials") or {}).items():
        for m in items or []:
            if isinstance(m, dict) and "id" in m:
                out[m["id"]] = (cat, m)
    return out


def ref_materials(d, seg, cat=None, type_=None, *, index=None):
    """段 extra_material_refs 引用到的素材 [(分类, 素材dict)]。"""
    idx = mat_index(d) if index is None else index
    out = []
    for r in _seg(d, seg).get("extra_material_refs", []) or []:
        hit = idx.get(r)
        if hit and (cat is None or hit[0] == cat) and (type_ is None or hit[1].get("type") == type_):
            out.append(hit)
    return out


def get_ref(d, seg, cat, type_=None):
    """段上第一个符合条件的伴生素材，没有返回 None。"""
    for c, m in ref_materials(d, seg, cat, type_):
        return m
    return None


def _attach(d, seg, cat, mat):
    """素材放入 materials[cat] 并挂到段 refs（都已存在则不重复）。"""
    lst = d.setdefault("materials", {}).setdefault(cat, [])
    if not any(m is mat for m in lst):
        lst.append(mat)
    refs = seg.setdefault("extra_material_refs", [])
    if mat["id"] not in refs:
        refs.append(mat["id"])
    return mat


def _ref_count(d, mat_id):
    return sum(1 for t in d.get("tracks", []) for s in t.get("segments", [])
               if mat_id==s.get("material_id") or mat_id in (s.get("extra_material_refs") or []))


def _detach(d, seg, mat, purge=True):
    """从段 refs 摘掉素材；没有别的段引用时连同 materials 一起删。"""
    refs = seg.setdefault("extra_material_refs", [])
    if mat["id"] in refs:
        refs.remove(mat["id"])
    if purge and _ref_count(d, mat["id"]) == 0:
        for items in d["materials"].values():
            if mat in items:
                items.remove(mat)
                break


def _one(d, seg, cat, type_, factory):
    """段上第一个符合条件（分类+type）的素材；没有则用 factory() 新建并挂上。"""
    m = get_ref(d, seg, cat, type_)
    if m is None:
        return _attach(d, seg, cat, factory())
    from .native import _isolate
    return _isolate(d,seg,cat,m)


def recalc_duration(d):
    """全片时长 = 所有段时间线终点的最大值。"""
    end = 0
    for t in d.get("tracks", []):
        for s in t.get("segments", []):
            tr = s.get("target_timerange") or {}
            end = max(end, tr.get("start", 0) + tr.get("duration", 0))
    d["duration"] = end
    return end


def empty_tail(d, seg, *, index=None):
    """恒速段的时间线时长比"取材长度÷倍速"多出来的部分（微秒）：这一截里没有内容（无声/定格）。
    少于半帧算对齐误差，返回 0；曲线变速段不判。"""
    src = (seg.get("source_timerange") or {}).get("duration")
    tgt = (seg.get("target_timerange") or {}).get("duration")
    if not src or not tgt or any(m.get('mode') for _,m in ref_materials(d,seg,'speeds','speed',index=index)):
        return 0
    tail = tgt - src / float(seg.get("speed") or 1.0)
    return int(tail) if tail > US / fps(d) / 2.0 else 0


def _frames(d, dur_us):
    """时长对齐到帧。"""
    frame = US / fps(d)
    return int(round(round(dur_us / frame) * frame))


def _seg_dur(seg):
    return (seg.get("target_timerange") or {}).get("duration", 0)


def _set_dur(d, seg, new_dur, ripple=True):
    """改段时间线时长；ripple=True 时同轨后面的片段跟着平移（主轨磁吸的效果）。"""
    tr = seg["target_timerange"]
    old = tr.get("duration", 0)
    start = tr.get("start", 0)
    tr["duration"] = int(new_dur)
    if ripple:
        track, _ = find_segment(d, seg)
        for s in track["segments"]:
            if s is not seg and (s.get("target_timerange") or {}).get("start", 0) >= start + old:
                s["target_timerange"]["start"] = s["target_timerange"].get("start", 0) + (int(new_dur) - old)
    recalc_duration(d)


# ---------------------------------------------------------------- 画面·基础
class KeyframeConflict(RuntimeError):
    """要写的静态属性上已经有关键帧（这时 clip 里的静态值不生效）。"""


def has_keyframes(d, seg, prop):
    """该属性（x/y/scale/scale_x/scale_y/rotation/alpha 或原始 KFType…）上是否有关键帧。"""
    pt = KF_TYPES.get(prop, prop)
    return any(k.get("property_type") == pt for k in (_seg(d, seg).get("common_keyframes") or []))


def _no_kf(d, seg, prop, keep):
    """属性一旦有了关键帧，面板和渲染只看关键帧，clip 里的静态值不生效（2026-12-06 GUI 实测）。
    所以静态写默认撞上关键帧就报错：要么先 clear_keyframes，要么明确传 keep_keyframes=True。"""
    if keep:
        return
    pt = KF_TYPES.get(prop, prop)
    hit = next((k for k in _seg(d, seg).get("common_keyframes") or [] if k.get("property_type") == pt), None)
    if hit is not None:
        raise KeyframeConflict("片段 %s 的 %r 已有 %d 个关键帧，静态值不会生效；先 clear_keyframes(d, seg, %r) "
                               "或传 keep_keyframes=True" % (_seg(d, seg).get("id", "")[:8], prop,
                                                             len(hit.get("keyframe_list") or []), prop))


def set_position(d, seg, x=None, y=None, keep_keyframes=False):
    """位置（像素，画布中心为原点；x 正=右，y 正=上）。面板显示值 = 像素×2。
    该轴已有关键帧时报 KeyframeConflict（静态值不生效）。"""
    seg = _seg(d, seg)
    w, h = canvas_size(d)
    tf = seg.setdefault("clip", {}).setdefault("transform", {})
    if x is not None:
        _no_kf(d, seg, "x", keep_keyframes)
        tf["x"] = x / (w / 2.0)
    if y is not None:
        _no_kf(d, seg, "y", keep_keyframes)
        tf["y"] = y / (h / 2.0)
    return tf


def get_position(d, seg):
    """(x, y) 像素。"""
    w, h = canvas_size(d)
    tf = (_seg(d, seg).get("clip") or {}).get("transform") or {}
    return tf.get("x", 0.0) * w / 2.0, tf.get("y", 0.0) * h / 2.0


def set_scale(d, seg, scale, y=None, keep_keyframes=False):
    """缩放（倍数，1.0=100%）。只给 scale = 等比；再给 y = 非等比（x=scale, y=y）。
    注意：等比缩放开关是段级字段 segment.uniform_scale（{}=开，{"on": False}=关），不在 clip 里。
    该轴已有缩放关键帧时报 KeyframeConflict。"""
    seg = _seg(d, seg)
    for prop in ("scale_x", "scale_y"):
        _no_kf(d, seg, prop, keep_keyframes)
    clip = seg.setdefault("clip", {})
    if y is None:
        clip["scale"] = {"x": float(scale), "y": float(scale)}
        seg["uniform_scale"] = {}
    else:
        clip["scale"] = {"x": float(scale), "y": float(y)}
        seg["uniform_scale"] = {"on": False}


def set_rotation(d, seg, deg, keep_keyframes=False):
    """旋转角度（度，正=顺时针）。已有旋转关键帧时报 KeyframeConflict。"""
    seg = _seg(d, seg)
    _no_kf(d, seg, "rotation", keep_keyframes)
    seg.setdefault("clip", {})["rotation"] = float(deg)


def set_opacity(d, seg, a, keep_keyframes=False):
    """不透明度 0~1。已有不透明度关键帧时报 KeyframeConflict。"""
    seg = _seg(d, seg)
    _no_kf(d, seg, "alpha", keep_keyframes)
    seg.setdefault("clip", {})["alpha"] = float(a)


def set_flip(d, seg, horizontal=None, vertical=None):
    """镜像（右键"镜像"= horizontal=True）。"""
    seg = _seg(d, seg)
    flip = seg.setdefault("clip", {}).setdefault("flip", {})
    if horizontal is not None:
        flip["horizontal"] = bool(horizontal)
    if vertical is not None:
        flip["vertical"] = bool(vertical)
    for k in ("horizontal", "vertical"):  # 191 协议不写 false
        if not flip.get(k):
            flip.pop(k, None)
    if not flip:
        seg["clip"].pop("flip", None)


def set_visible(d, seg, on):
    """停用片段（右键"停用"）= False；恢复 = True。"""
    seg = _seg(d, seg)
    if on:
        seg.pop("visible", None)
    else:
        seg["visible"] = False


def set_color_tag(d, seg, color="#973d40"):
    """片段颜色标记（右键 选中同色片段 色点）。取消用 clear_color_tag。"""
    _seg(d, seg)["segment_color_tag"] = color


def clear_color_tag(d, seg):
    """取消片段颜色标记。"""
    _seg(d, seg).pop("segment_color_tag", None)


# ---------------------------------------------------------------- 变形
def _video_material(d, seg):
    seg = _seg(d, seg)
    hit = mat_index(d).get(seg.get("material_id"))
    if not hit or hit[1].get("type") not in ("video", "photo"):
        raise ValueError("该段不是视频/图片段")
    return hit[1]


def set_corner_pin(d, seg, upper_left=None, upper_right=None, lower_left=None, lower_right=None):
    """变形（四角点）。各角给 (dx, dy) 像素偏移量（dx 正=右，dy 正=下）。
    注意：挂在视频素材上——同一素材的多个段共享。"""
    vm = _video_material(d, seg)
    w2 = float(vm.get("width", 1080)) / 2.0
    h2 = float(vm.get("height", 1920)) / 2.0
    cp = vm.setdefault("corner_pin", {"id": new_id()})
    cp["enable_corner_pin"] = True
    info = cp.setdefault("corner_pin_info", {})
    for key, val in (("upper_left", upper_left), ("upper_right", upper_right),
                     ("lower_left", lower_left), ("lower_right", lower_right)):
        if val is None:
            continue
        sx = -1.0 if "left" in key else 1.0
        sy = -1.0 if "upper" in key else 1.0
        info[key + "_x"] = sx + val[0] / w2
        info[key + "_y"] = sy + val[1] / h2
    return cp


def clear_corner_pin(d, seg):
    """取消勾选变形（角点数值保留，与剪映一致）。"""
    cp = _video_material(d, seg).get("corner_pin")
    if cp:
        cp.pop("enable_corner_pin", None)


# ---------------------------------------------------------------- 变速
def get_speed(d, seg):
    """当前倍数（曲线变速返回平均倍数）。"""
    seg = _seg(d, seg)
    sp = get_ref(d, seg, "speeds", "speed")
    return float((sp or {}).get("speed") or seg.get("speed") or 1.0)


def _anims(d, seg):
    m = get_ref(d, seg, "material_animations")
    return (m or {}).get("animations", []) or []


def _tail_overlap(d, seg):
    """片段尾部被转场占掉的时长（微秒）：尾部挂着叠化转场时，按 转场时长÷2 算。
    转场横跨两段的接缝，剪映把本段的"可见尾部"延长这么多（素材不够就补重复帧，界面提示
    "添加重复帧创建转场"），out 动画的起点按延长后的尾部算。2026-12-06 实测：2s 转场让 out 的 start 后移 1s。"""
    tot = 0
    for _, t in ref_materials(d, seg, "transitions"):
        if t.get("is_overlap", True):
            tot += int(t.get("duration") or 0) // 2
    return int(tot)


def _fix_anim(d, seg):
    """按剪映的规矩重算 out/group 的起点：out 贴片段尾（尾部有转场时按延长后的尾部，见 _tail_overlap）、
    group 夹在 in 与 out 之间（按时间线时长）。"""
    dur = _seg_dur(seg)
    tail = _tail_overlap(d, seg)
    for a in _anims(d, seg):
        t = a.get("type")
        if t == "out":
            a["start"] = max(0, dur - int(a.get("duration", 0))) + tail
        elif t == "group":
            i = next((int(x.get("duration", 0)) for x in _anims(d, seg) if x.get("type") == "in"), 0)
            o = next((int(x.get("duration", 0)) for x in _anims(d, seg) if x.get("type") == "out"), 0)
            a["start"] = i
            a["duration"] = max(0, dur - i - o)


def _rescale_anim(d, seg, old_speed, new_speed):
    """改倍速时把动画时长按 旧/新 缩放（剪映行为：动画覆盖的源片范围不变，时间线时长随倍速变）。"""
    if old_speed > 0 and abs(old_speed - new_speed) > 1e-9:
        k = old_speed / new_speed
        for a in _anims(d, seg):
            if "duration" in a:
                a["duration"] = max(1, int(round(a["duration"] * k)))
    _fix_anim(d, seg)


def _speed_material(d, seg):
    sp = _one(d, seg, "speeds", "speed", lambda: {"id": new_id(), "type": "speed"})
    sp_id = sp["id"]
    sp.clear()
    sp["id"] = sp_id
    sp["type"] = "speed"
    return sp


def set_speed(d, seg, speed, tone_modify=False, ripple=True):
    """常规变速。speed>1 加快；目标时长=源时长/倍数（对齐到帧）。
    ripple=True：同轨后续片段跟着平移。tone_modify=True：声音变调。"""
    seg = _seg(d, seg)
    speed = float(speed)
    if speed <= 0:
        raise ValueError("倍数必须 > 0")
    src = (seg.get("source_timerange") or {}).get("duration")
    if not src:
        raise ValueError("片段没有 source_timerange.duration，无法变速")
    old = get_speed(d, seg)
    sp = _speed_material(d, seg)
    _set_dur(d, seg, _frames(d, src / speed), ripple)
    if abs(speed - 1.0) > 1e-9 or tone_modify:
        sp["speed"] = speed
        seg["speed"] = speed
    else:
        seg.pop("speed", None)
    if tone_modify:
        seg["is_tone_modify"] = True
    else:
        seg.pop("is_tone_modify", None)
    _rescale_anim(d, seg, old, speed)
    return speed


def curve_duration(src_us, curve):
    """曲线变速后的时间线时长估算（微秒）。模型：每段 2×Δ源/(v起+v止)——对"蒙太奇/闪进"误差 <0.2%，
    自定义折线（同 x 跳变）误差约 2~4%。"""
    tot = 0.0
    pts = sorted(curve)
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if y0 <= 0 or y1 <= 0:
            raise ValueError("倍数必须 > 0")
        if x1 > x0:
            tot += (x1 - x0) * 2.0 / (y0 + y1)
    return int(round(src_us * tot))


CURVE_PRESETS = {
    # 11.7 面板预设的实测点列（x=源片进度 0~1，y=倍数）；时长模型误差均 <0.3%
    "蒙太奇": [(0.0, 0.9), (0.1, 0.9), (0.5, 6.8), (0.65, 0.3), (0.8, 1.0), (1.0, 1.0)],
    "英雄时刻": [(0.0, 1.0), (0.35, 5.5), (0.45, 0.5), (0.55, 0.5), (0.65, 5.5), (1.0, 1.0)],
    "子弹时间": [(0.0, 5.2), (0.4, 5.2), (0.46, 0.5), (0.54, 0.5), (0.6, 5.2), (1.0, 5.2)],
    "跳接": [(0.0, 0.6), (0.43, 0.6), (0.5, 6.0), (0.57, 0.6), (1.0, 0.6)],
    "闪进": [(0.0, 5.2), (0.4, 5.2), (0.6, 1.0), (1.0, 1.0)],
    "闪出": [(0.0, 1.0), (0.4, 1.0), (0.6, 5.2), (1.0, 5.2)],
}


def set_curve_speed(d, seg, curve, speed=None, name="自定义", ripple=True):
    """曲线变速。curve=[(x, 倍数)...]（x=源片进度 0~1）或 CURVE_PRESETS 里的名字。
    speed=面板"平均倍数"，默认 源时长/估算时长。"""
    seg = _seg(d, seg)
    if isinstance(curve, str):  # 预设名：点列取实测值，曲线名默认就用预设名
        if curve not in CURVE_PRESETS:
            raise ValueError("未知曲线预设 %r，可用：%s" % (curve, "、".join(CURVE_PRESETS)))
        if name == "自定义":
            name = curve
        curve = CURVE_PRESETS[curve]
    if len(curve) < 2:
        raise ValueError("曲线至少 2 个点")
    src = (seg.get("source_timerange") or {}).get("duration")
    if not src:
        raise ValueError("片段没有 source_timerange.duration，无法变速")
    dur = _frames(d, curve_duration(src, curve))
    avg = float(speed) if speed else src / float(dur)
    _set_dur(d, seg, dur, ripple)
    sp = _speed_material(d, seg)
    sp["mode"] = 1
    sp["speed"] = avg
    sp["curve_speed"] = {"id": new_id(), "name": name,
                         "speed_points": [{"x": float(x), "y": float(y)} for x, y in sorted(curve)]}
    seg["speed"] = avg
    seg.pop("is_tone_modify", None)
    _fix_anim(d, seg)
    return sp


def clear_speed(d, seg):
    """恢复 1.0 倍。"""
    return set_speed(d, seg, 1.0)


# ---------------------------------------------------------------- 曲线变速段的时间换算
def curve_points(d, seg):
    """曲线变速段的点列 [(源进度 0~1, 倍数)]（按进度排序）；不是曲线段返回 None。"""
    sp = get_ref(d, seg, "speeds", "speed") or {}
    pts = (sp.get("curve_speed") or {}).get("speed_points") or []
    return sorted((float(p["x"]), float(p["y"])) for p in pts) if sp.get("mode") and len(pts) >= 2 else None


def _curve_segs(seg, pts):
    """曲线段的分段表 [(x0, x1, v0, v1, 段时长, 段在片段内的时间线起点)]（微秒）。
    剪映的模型（2026-12-06 在"蒙太奇"上实测 44 个采样点）：相邻两点之间，时间线时长恰好是
    Δ进度 × 源时长 × 2/(v起+v止)（剪映写的平均倍数与它吻合到 1e-7），段内速度按平滑缓动从 v起 过渡到 v止。"""
    S = float((seg.get("source_timerange") or {}).get("duration") or 0)
    out, t = [], 0.0
    for (x0, v0), (x1, v1) in zip(pts, pts[1:]):
        T = (x1 - x0) * S * 2.0 / (v0 + v1) if x1 > x0 and v0 > 0 and v1 > 0 else 0.0
        out.append((x0, x1, v0, v1, T, t))
        t += T
    return out


def _ease_g(u):
    """三次 smoothstep 的积分 ∫(3w²-2w³)dw：段内"已走过的速度变化量"占全段的比例。"""
    return u * u * u - 0.5 * u ** 4


def _ease_solve(p, v0, v1):
    """段内"已走完的路程占本段的比例" p → "已用时间占本段的比例" u。
    路程比例 = [v0·u + (v1-v0)·g(u)] / 平均速度；倍数都 > 0，左边对 u 单调，二分即可。"""
    if abs(v1 - v0) < 1e-12:
        return p
    target = (v0 + v1) / 2.0 * p
    lo, hi = 0.0, 1.0
    for _ in range(40):
        mid = (lo + hi) / 2.0
        if v0 * mid + (v1 - v0) * _ease_g(mid) < target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def to_timeline_time(d, seg, src_us):
    """片段的源素材时刻 → 时间线时刻（微秒）。恒速段和曲线变速段都支持。"""
    seg = _seg(d, seg)
    t_start = (seg.get("target_timerange") or {}).get("start", 0)
    src0 = (seg.get("source_timerange") or {}).get("start", 0)
    pts = curve_points(d, seg)
    if not pts:
        return t_start + int(round((src_us - src0) / float(seg.get("speed") or 1.0)))
    S = float((seg.get("source_timerange") or {}).get("duration") or 0)
    x = min(max((src_us - src0) / S, 0.0), 1.0)
    segs = _curve_segs(seg, pts)
    for i, (x0, x1, v0, v1, T, t0) in enumerate(segs):
        if x <= x1 or i == len(segs) - 1:
            if T <= 0 or x1 <= x0:
                return t_start + int(round(t0 + T))
            u = _ease_solve(min(max((x - x0) / (x1 - x0), 0.0), 1.0), v0, v1)
            return t_start + int(round(t0 + T * u))


def to_source_time(d, seg, t_us):
    """时间线时刻 → 该片段的源素材时刻（微秒）。191 里关键帧/标记存的都是源时间。
    恒速段：源起点 + 片段内偏移×倍速；曲线变速段按剪映的曲线模型反算（2026-12-06 在剪映里量了 62 个关键帧图钉，
    未裁剪和裁剪过的段都量了：与库的换算相差均方根约 13ms、最大约 30ms，即 50fps 下 1.5 帧以内）。
    曲线的 0~1 对应片段当前的取材范围——裁剪过的曲线段也按这个算（剪映界面里裁剪后曲线重新铺满，已实测）。"""
    seg = _seg(d, seg)
    src0 = (seg.get("source_timerange") or {}).get("start", 0)
    off = t_us - (seg.get("target_timerange") or {}).get("start", 0)
    pts = curve_points(d, seg)
    if not pts:
        return src0 + int(round(off * float(seg.get("speed") or 1.0)))
    S = float((seg.get("source_timerange") or {}).get("duration") or 0)
    segs = _curve_segs(seg, pts)
    for i, (x0, x1, v0, v1, T, t0) in enumerate(segs):
        if (T > 0 and off <= t0 + T) or i == len(segs) - 1:
            if T <= 0:
                continue
            u = min(max((off - t0) / T, 0.0), 1.0)   # 时间比例 → 路程比例（smoothstep 的积分）
            p = (v0 * u + (v1 - v0) * _ease_g(u)) / ((v0 + v1) / 2.0)
            return src0 + int(round((x0 + (x1 - x0) * p) * S))
    return src0 + int(round(S))


# ---------------------------------------------------------------- 关键帧
KF_TYPES = {
    "x": "KFTypePositionX", "y": "KFTypePositionY",
    "scale": "KFTypeScaleX", "scale_x": "KFTypeScaleX", "scale_y": "KFTypeScaleY",
    "rotation": "KFTypeRotation", "alpha": "KFTypeAlpha",
}


def set_keyframes(d, seg, prop, points, time_base="timeline"):
    """关键帧。prop: x/y（像素）/scale/scale_x/scale_y（倍数）/rotation（度）/alpha（0~1），或原始 KFType… 名。
    points=[(t, 值), ...]。t 的含义由 time_base 决定：
      "timeline"——片段内的时间线偏移；恒速段和曲线变速段都自动换算成源素材时间（剪映存的是源时间）；
      "source"——直接给源素材绝对时间。
    同一属性重复调用=整体替换。"""
    seg = _seg(d, seg)
    pt = KF_TYPES.get(prop, prop)
    w, h = canvas_size(d)
    t_start = (seg.get("target_timerange") or {}).get("start", 0)
    if time_base not in ("timeline", "source"):
        raise ValueError("time_base 只能是 'timeline' 或 'source'")
    lst = []
    seen=set()
    for t, v in points:
        if time_base=='timeline' and not 0<=t<=_seg_dur(seg):
            raise ValueError('关键帧超出时间线片段')
        offset = to_source_time(d, seg, t_start + float(t)) if time_base == "timeline" else float(t)
        src=seg.get('source_timerange') or {}
        lo=src.get('start',0)
        if time_base=='source' and not lo<=offset<=lo+src.get('duration',_seg_dur(seg)):
            raise ValueError('关键帧超出取材区间')
        if round(offset) in seen:
            raise ValueError('关键帧时间重复')
        seen.add(round(offset))
        if prop == "x":
            v = v / (w / 2.0)
        elif prop == "y":
            v = v / (h / 2.0)
        lst.append({"id": new_id(), "time_offset": int(round(offset)),
                    "left_control": {"x": 0.0, "y": 0.0}, "right_control": {"x": 0.0, "y": 0.0},
                    "values": [float(v)]})
    lst.sort(key=lambda k: k["time_offset"])
    kfs = seg.setdefault("common_keyframes", [])
    kfs[:] = [k for k in kfs if k.get("property_type") != pt]
    entry = {"id": new_id(), "material_id": "", "property_type": pt, "keyframe_list": lst}
    kfs.append(entry)
    return entry


def clear_keyframes(d, seg, prop=None):
    """清除关键帧；prop=None 清该段全部关键帧。"""
    seg = _seg(d, seg)
    kfs = seg.setdefault("common_keyframes", [])
    if prop is None:
        kfs.clear()
    else:
        pt = KF_TYPES.get(prop, prop)
        kfs[:] = [k for k in kfs if k.get("property_type") != pt]
    if not kfs:
        seg.pop("common_keyframes", None)


# ---------------------------------------------------------------- 音频
def set_volume_db(d, seg, db):
    """音量（dB）。0=原始音量，-6=减半，-60≈静音。"""
    seg = _seg(d, seg)
    v = 10 ** (float(db) / 20.0)
    seg["volume"] = v
    if v > 1e-6:
        seg["last_nonzero_volume"] = v
    return v


def get_volume_db(seg):
    """当前音量（dB）。静音（volume=0）或异常负值按 -120 dB。"""
    v = float(seg.get("volume", 1.0))
    if v <= 0:
        return -120.0
    return 20 * math.log10(v)


def set_fade(d, seg, fade_in=None, fade_out=None):
    """淡入/淡出（微秒）。视频段和音频段都可用。"""
    seg = _seg(d, seg)
    m = get_ref(d, seg, "audio_fades", "audio_fade")
    if m is None:
        m = _attach(d, seg, "audio_fades", {"id": new_id(), "type": "audio_fade"})
    if fade_in is not None:
        m["fade_in_duration"] = int(fade_in)
    if fade_out is not None:
        m["fade_out_duration"] = int(fade_out)
    if not m.get("fade_in_duration") and not m.get("fade_out_duration"):
        return clear_fade(d, seg)
    vm = mat_index(d).get(seg.get("material_id"))
    if vm and vm[1].get("type") == "video":
        from .native import _isolate
        _isolate(d,seg,*vm)["audio_fade"] = copy.deepcopy(m)
    return m


def clear_fade(d, seg):
    """去掉淡入淡出。"""
    seg = _seg(d, seg)
    m = get_ref(d, seg, "audio_fades", "audio_fade")
    if m is not None:
        _detach(d, seg, m)
    vm = mat_index(d).get(seg.get("material_id"))
    if vm and vm[1].get("type") == "video":
        from .native import _isolate
        _isolate(d,seg,*vm).pop("audio_fade", None)


def set_pitch(d, seg, semitones, cents=0.0):
    """变调（半音）。"""
    seg = _seg(d, seg)
    m = get_ref(d, seg, "audio_pitch_shifts")
    if m is None:
        m = _attach(d, seg, "audio_pitch_shifts", {"id": new_id()})
    m["enable_pitch_shift"] = True
    m["semitones"] = float(semitones)
    m["cents"] = float(cents)
    return m


def clear_pitch(d, seg):
    """去掉变调。"""
    seg = _seg(d, seg)
    m = get_ref(d, seg, "audio_pitch_shifts")
    if m is not None:
        _detach(d, seg, m)


def set_pan(d, seg, value):
    """立体声平衡 -100~100（负=偏左，正=偏右）。"""
    seg = _seg(d, seg)
    m = get_ref(d, seg, "audio_pannings", "audio_panning")
    if m is None:
        m = _attach(d, seg, "audio_pannings", {"id": new_id(), "type": "audio_panning"})
    m["enable_panning"] = True
    m["panning_value"] = float(value)
    return m


def clear_pan(d, seg):
    """去掉左右平衡（回到居中）。"""
    seg = _seg(d, seg)
    m = get_ref(d, seg, "audio_pannings", "audio_panning")
    if m is not None:
        _detach(d, seg, m)


def set_channel(d, seg, mode):
    """声道配置（音频›基础›声道配置）。0=无；1=将左侧声道填充至右侧声道；2=将右侧声道填充至左侧声道
    （GUI 实测对应关系）。面板只对部分片段显示这一节，外部写都能存住。"""
    seg = _seg(d, seg)
    # 段上一般已有一条默认的声道映射伴生素材（剪映写的 type 是 "none"），直接改它，不要再挂一条
    hit = ref_materials(d, seg, "sound_channel_mappings")
    m = hit[0][1] if hit else _attach(d, seg, "sound_channel_mappings", {"id": new_id(), "type": "none"})
    if int(mode) == 0:
        m.pop("audio_channel_mapping", None)
        m.pop("is_config_open", None)
    else:
        m["audio_channel_mapping"] = int(mode)
        m["is_config_open"] = True
    return m


# ---------------------------------------------------------------- 工程级参数（草稿设置）
def set_fps(d, value):
    """草稿帧率（草稿设置›时间线参数）。面板可选 24/25/29.97/30/50/59.94/60；30 是默认值（191 不写 fps 键）。
    只改这个键；剪映打开后会把各时间点重新吸附到新帧格（GUI 实测 50→30：关键帧 8042055→8033333）。"""
    v = float(value)
    if abs(v - 30.0) < 1e-6:
        d.pop("fps", None)
    else:
        d["fps"] = v
    return v


CANVAS_PRESETS = {"9:16": (1080, 1920)}  # 面板预设 → 画布尺寸，目前只实测了这一个


def set_canvas(d, width=None, height=None, ratio=None):
    """画布（草稿设置›比例/分辨率）。
    - 只给 ratio="9:16"：用预设尺寸，canvas_config.ratio 写成 "9:16"；
    - 给 width/height：显式尺寸，ratio 默认记 "custom"（其它预设的比例串没采集，不要自己编）；
    - ratio=None 且不给尺寸：回到"适应（原始）"，只删 ratio 键、尺寸不变。"""
    c = d.setdefault("canvas_config", {})
    if width is None and height is None:
        if ratio is None:  # 适应（原始）
            c.pop("ratio", None)
            return dict(c)
        if ratio not in CANVAS_PRESETS:
            raise ValueError("不给尺寸时 ratio 只能是 %s（custom 必须给 width/height）" % "、".join(CANVAS_PRESETS))
        width, height = CANVAS_PRESETS[ratio]
    c["width"], c["height"] = int(width), int(height)
    c["ratio"] = ratio or "custom"
    return dict(c)


# ---------------------------------------------------------------- 时间与结构
def set_target_range(d, seg, start=None, duration=None, ripple=False):
    """改片段在时间线上的位置/时长（不做变速）。ripple=True 时同轨后面的片段跟着平移。"""
    seg = _seg(d, seg)
    if start is not None:
        old = (seg.get("target_timerange") or {}).get("duration", 0)
        seg.setdefault("target_timerange", {})["start"] = int(start)
        if duration is not None:
            _set_dur(d, seg, duration, ripple)
        else:
            _set_dur(d, seg, old, ripple)
    elif duration is not None:
        _set_dur(d, seg, duration, ripple)
    return seg["target_timerange"]


def _prune_outside(d, seg, lo, hi):
    """把源时间不在 [lo, hi] 里的关键帧、标记从这个段上去掉（剪映界面裁剪时就是这么做的）。"""
    for k in seg.get("common_keyframes") or []:
        k["keyframe_list"] = [q for q in k.get("keyframe_list", []) if lo <= q.get("time_offset", 0) <= hi]
    seg["common_keyframes"] = [k for k in seg.get("common_keyframes") or [] if k.get("keyframe_list")]
    if not seg["common_keyframes"]:
        seg.pop("common_keyframes", None)
    for _, m in ref_materials(d, seg, "time_marks"):
        m["mark_items"] = [it for it in m.get("mark_items") or [] if lo <= (it.get("time_range") or {}).get("start", 0) <= hi]
        if not m["mark_items"]:
            _detach(d, seg, m)


def trim_source(d, seg, src_start=None, src_dur=None, ripple=True):
    """裁剪：改取素材的范围（source_timerange，微秒），时间线时长跟着变（对齐到帧）。只给一个参数就只改一头。
    恒速段：新时长 = 新取材时长 ÷ 倍速。
    曲线变速段：剪映把曲线重新铺满新的取材范围（曲线点、平均倍数都不动），新时长按曲线重算——
    2026-12-06 在剪映里拖边缘裁剪曲线段，存下来的就是这样，之后量的关键帧位置与本库换算相差 ≤30ms。
    新范围之外的关键帧、标记一并去掉（剪映界面裁剪也会丢）。
    动画：开头被整个裁进入场动画的时长之后，入场动画被去掉（剪映的行为）；out/group 按新时长重排。"""
    seg = _seg(d, seg)
    src = seg.setdefault("source_timerange", {})
    new_start = int(src_start) if src_start is not None else src.get("start", 0)
    new_dur=int(src_dur) if src_dur is not None else src.get('duration',0)
    mat=mat_index(d).get(seg.get('material_id'),(None,{}))[1]
    if new_start<0 or new_dur<=0 or (mat.get('duration') and mat.get('type')!='photo' and new_start+new_dur>mat['duration']):
        raise ValueError('裁剪范围超出可用素材')
    # 新起点在"旧"时间线上的位置：要在改取材范围之前算（曲线段的换算依赖旧的取材时长）
    cut_l = 0
    if new_start > src.get("start", 0):
        old = dict(seg)
        old["source_timerange"] = dict(src)
        cut_l = to_timeline_time(d, old, new_start) - (seg.get("target_timerange") or {}).get("start", 0)
    if src_start is not None:
        src["start"] = int(src_start)
    if src_dur is not None:
        src["duration"] = int(src_dur)
    pts = curve_points(d, seg)
    if pts:
        new = _frames(d, curve_duration(src["duration"], pts))
    else:
        new = _frames(d, src["duration"] / float(seg.get("speed") or 1.0))
    _set_dur(d, seg, new, ripple)
    _prune_outside(d, seg, src.get("start", 0), src.get("start", 0) + src["duration"])
    anims = _anims(d, seg)
    for a in list(anims):
        if a.get("type") == "in" and cut_l >= int(a.get("duration") or 0) > 0:
            anims.remove(a)
    _fix_anim(d, seg)
    return src


def delete_segment(d, seg):
    """删除片段：从轨道移除，并清掉只被它引用的伴生素材。"""
    track, seg = find_segment(d, seg)
    if seg.get("group_id"):
        raise ValueError("删除前请先解除组合，防止留下悬空成员")
    refs = list(dict.fromkeys(seg.get("extra_material_refs") or []))
    track["segments"].remove(seg)
    idx = mat_index(d)
    if idx.get(seg.get("material_id"), (None,))[0] in ("texts","stickers","effects","video_effects","placeholders"):
        refs.append(seg["material_id"])
    for r in refs:  # 只被它引用的伴生素材一并清掉；媒体本体（videos/audios）留在素材库
        hit = idx.get(r)
        if hit and _ref_count(d, r) == 0:
            d["materials"][hit[0]].remove(hit[1])
    recalc_duration(d)


def split_segment(d, seg, offset_us):
    """分割（Ctrl+B）：在片段内 offset_us 处切成两段，返回 (前半, 后半)。两段各自持有一份伴生素材副本。"""
    track, seg = find_segment(d, seg)
    if seg.get("group_id") or get_ref(d,seg,"drafts"):
        raise ValueError("组合请先解除，复合片段请先展开")
    tr = seg["target_timerange"]
    start, dur = tr.get("start", 0), tr.get("duration", 0)
    if not seg.get('source_timerange') and segment_kind(d,seg) in ('text','sticker'):
        from .compound import _split_overlay
        return _split_overlay(d,seg,offset_us)
    if offset_us <= 0 or offset_us >= dur:
        raise ValueError("分割点必须在片段内部")
    speed = float(seg.get("speed") or 1.0)
    if (get_ref(d, seg, "speeds", "speed") or {}).get("mode"):
        raise ValueError("曲线变速段不能分割，请先恢复恒速（clear_speed）")
    from .native import _isolate
    for cat,mat in ref_materials(d,seg):
        if cat in ('beats','time_marks','material_animations'):
            _isolate(d,seg,cat,mat)
    back = copy.deepcopy(seg)
    back["id"] = new_id()
    for k in back.get("common_keyframes") or []:
        k['id']=new_id()
        for point in k.get("keyframe_list") or []:
            point['id']=new_id()
    src0 = dict(seg.get("source_timerange") or {})
    s_start, s_dur = src0.get("start", 0), src0.get("duration", 0)
    front_dur = _frames(d, offset_us)
    cut_src = s_start + int(round(front_dur * speed))
    if not 0 < front_dur < dur or not s_start < cut_src < s_start + s_dur:
        raise ValueError("分割点对齐到帧后超出有效取材区间")
    seg["source_timerange"] = {"start": s_start, "duration": cut_src - s_start}
    back["source_timerange"] = {"start": cut_src, "duration": s_start + s_dur - cut_src}
    _set_dur(d, seg, front_dur, ripple=False)
    back["target_timerange"] = {"start": start + front_dur, "duration": dur - front_dur}
    # 伴生素材各持一份副本；转场属于原来"片段尾"，挪给后半段
    idx = mat_index(d)
    for i, r in enumerate(list(back.get("extra_material_refs") or [])):
        hit = idx.get(r)
        if not hit:
            continue
        clone = copy.deepcopy(hit[1])
        clone["id"] = new_id()
        d["materials"][hit[0]].append(clone)
        back["extra_material_refs"][i] = clone["id"]
        if hit[0] == "transitions":
            seg["extra_material_refs"].remove(r)
            if not _ref_count(d, r):
                d["materials"][hit[0]].remove(hit[1])
    for s, is_front in ((seg, True), (back, False)):  # 关键帧/标记/节拍点按源时间归入各自半段
        lo = s["source_timerange"]["start"]
        hi = lo + s["source_timerange"]["duration"]
        inside = (lambda t: lo <= t < hi) if is_front else (lambda t: lo <= t <= hi)
        for k in s.get("common_keyframes") or []:
            k["keyframe_list"] = [q for q in k.get("keyframe_list", []) if lo <= q.get("time_offset", 0) <= hi]
        s["common_keyframes"] = [k for k in s.get("common_keyframes") or [] if k.get("keyframe_list")]
        if not s["common_keyframes"]:
            s.pop("common_keyframes", None)
        for _, m in ref_materials(d, s, "time_marks"):
            m["mark_items"] = [it for it in m.get("mark_items") or [] if inside((it.get("time_range") or {}).get("start", 0))]
            if not m["mark_items"]:
                _detach(d, s, m)
        for _, b in ref_materials(d, s, "beats"):
            if b.get("user_beats"):
                b["user_beats"] = [t for t in b["user_beats"] if inside(t)]
                if not b["user_beats"]:
                    b.pop("user_beats", None)
    _fix_anim(d, seg)
    _fix_anim(d, back)
    track["segments"].insert(track["segments"].index(seg) + 1, back)
    recalc_duration(d)
    return seg, back


# ---------------------------------------------------------------- 标记（挂在片段上）
MARK_COLORS = {"青": "#00c1cd", "红": "#FC7265", "橙": "#F09B43", "绿": "#A2C15E", "紫": "#A475D2"}  # 标记弹窗 5 色


def _marks_mat(d, seg, create=False):
    """段上的 time_marks 素材；没有且 create=True 时新建并挂到段的 refs。"""
    for _, m in ref_materials(d, seg, "time_marks"):
        return m
    if not create:
        return None
    seg = _seg(d, seg)
    m = {"id": new_id(), "mark_items": []}
    d.setdefault("materials", {}).setdefault("time_marks", []).append(m)
    seg.setdefault("extra_material_refs", []).insert(0, m["id"])  # 剪映把它插在 refs 最前
    return m


def add_marker(d, seg, time_us, title=None, color="青", time_base="timeline"):
    """标记（时间线工具栏"添加标记"/快捷键 M）。191 协议里标记挂在片段上（段 refs → materials.time_marks
    的 mark_items），时刻存片段的源时间。seg=None 时自动取 time_us 处主轨上的片段。
    time_us 默认是时间线时刻（恒速段、曲线变速段都自动换算）；time_base="source" 给源时间。
    title 默认"标记 0N"（剪映的默认命名）；color 给 MARK_COLORS 的颜色名或 '#rrggbb'。返回标记项。"""
    seg = _seg(d, seg) if seg is not None else segment_at(d, time_us)
    if seg is None:
        raise KeyError("时间线 %.3fs 处没有片段，标记必须挂在片段上" % (time_us / float(US)))
    start = to_source_time(d, seg, time_us) if time_base == "timeline" else int(time_us)
    if title is None:
        title = "标记 %02d" % (len(list_markers(d)) + 1)
    item = {"id": new_id(), "time_range": {"start": start}, "color": MARK_COLORS.get(color, color), "title": title}
    from .native import _isolate
    _isolate(d,seg,'time_marks',_marks_mat(d, seg, True)).setdefault("mark_items", []).append(item)
    return item


def list_markers(d, *, index=None):
    """全部标记 [(时间线时刻us, 标题, 颜色, 段dict)]，按时间排序。曲线变速段上的标记也按真实曲线折回时间线时间。
    第 4 项是整个片段 dict（很大）——只为拿段 id 用，打印时取 s["id"][:8]，别整个 print。"""
    out = []
    index=mat_index(d) if index is None else index
    for t in d.get("tracks", []):
        for s in t.get("segments", []):
            for _, m in ref_materials(d, s, "time_marks",index=index):
                for it in m.get("mark_items") or []:
                    out.append((to_timeline_time(d, s, (it.get("time_range") or {}).get("start", 0)),
                                it.get("title", ""), it.get("color"), s))
    return sorted(out, key=lambda r: (r[0], r[3].get("id", "")))


def remove_marker(d, seg, title=None, time_us=None, time_base="timeline"):
    """删片段上的标记：按标题，或按时刻（容差半帧）。返回删掉的数量。"""
    seg = _seg(d, seg)
    m = _marks_mat(d, seg)
    if m is None:
        return 0
    st = None
    if time_us is not None:
        st = to_source_time(d, seg, time_us) if time_base == "timeline" else int(time_us)
    tol = US / fps(d) / 2.0

    def hit(it):
        q = (it.get("time_range") or {}).get("start", 0)
        return (title is not None and it.get("title") == title) or (st is not None and abs(q - st) <= tol)

    keep = [it for it in m.get("mark_items") or [] if not hit(it)]
    n = len(m.get("mark_items") or []) - len(keep)
    from .native import _isolate
    m=_isolate(d,seg,'time_marks',m)
    m["mark_items"] = keep
    if not keep:
        _detach(d, seg, m)
    return n


def clear_markers(d, seg=None):
    """清标记：不给 seg 清全片。返回删掉的数量。"""
    segs = [_seg(d, seg)] if seg is not None else [s for t in d.get("tracks", []) for s in t.get("segments", [])]
    n = 0
    for s in segs:
        for _, m in ref_materials(d, s, "time_marks"):
            n += len(m.get("mark_items") or [])
            _detach(d, s, m)
    return n


def separate_audio(d, seg):
    """分离音频（右键/Alt+Shift+L）：在新增的 audio 轨上生成一条"原声"段，视频段的数据不动。
    之后剪映不再播视频段自己的声音——靠视频素材上的分离标记（has_sound_separated），不是把音量写成 0。
    依赖本工程已有的 4 伴生素材（speed/canvas/sound_channel/vocal_sep）。"""
    track, seg = find_segment(d, seg)
    vm = mat_index(d)[seg["material_id"]][1]
    if vm.get("type") != "video" or vm.get("has_sound_separated"):
        raise ValueError("只能对未分离过的视频段操作")
    from .native import _isolate
    vm=_isolate(d,seg,'videos',vm)
    mats = d.setdefault("materials", {})
    aud = {"id": new_id(), "type": "video_original_sound", "name": vm.get("material_name", ""),
           "duration": vm.get("duration", 0), "path": vm.get("path", ""), "video_id": vm["id"],
           "resource_id": "", "check_flag": 3, "local_material_id": vm.get("local_material_id", ""),
           "similiar_music_info": {}, "tts_benefit_info": {"benefit_type": "none"}}
    mats.setdefault("audios", []).append(aud)
    new_seg = {k: copy.deepcopy(v) for k, v in seg.items()
               if k in ("source_timerange", "target_timerange", "speed", "volume", "last_nonzero_volume", "is_tone_modify")}
    new_seg["id"] = new_id()
    new_seg["material_id"] = aud["id"]
    idx = mat_index(d)
    audio_cats = ("speeds", "placeholder_infos", "sound_channel_mappings", "vocal_separations", "audio_fades",
                  "audio_effects", "beats", "audio_pannings", "audio_pitch_shifts")
    new_refs = []
    for r in seg.get("extra_material_refs", []):  # 视频段上的音频类伴生，各复制一份给新音频段
        hit = idx.get(r)
        if hit and hit[0] in audio_cats:
            clone = copy.deepcopy(hit[1])
            clone["id"] = new_id()
            mats[hit[0]].append(clone)
            new_refs.append(clone["id"])
    new_seg.update({"extra_material_refs": new_refs, "render_timerange": {}, "enable_lut": False,
                    "enable_adjust": False, "enable_hsl": False, "responsive_layout": {},
                    "enable_adjust_mask": False, "source": "segmentsourcenormal"})
    from .jy_effects import _free_track
    r=seg["target_timerange"]
    dest=_free_track(d,'audio',r.get('start',0),r['duration'])
    dest['segments'].append(new_seg)
    dest['segments'].sort(key=lambda s:s['target_timerange'].get('start',0))
    vm["has_sound_separated"] = True
    vm["extra_type_option"] = 1
    cfg = d.setdefault("config", {})
    cfg["original_sound_last_index"] = int(cfg.get("original_sound_last_index", 0)) + 1
    recalc_duration(d)
    return new_seg


# ---------------------------------------------------------------- 加片段
_IMG_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")
_PHOTO_US = 10800000000  # 图片素材的"素材时长"（剪映默认写 10800 秒）


def media_tool(name):
    """ffprobe / ffmpeg：PATH 里有就用；没有就用剪映自带的（macOS 官网版在 .app/Contents/Resources，
    Windows 在版本目录 Resources），都没有原样返回名字让系统报找不到。"""
    import shutil
    if shutil.which(name):
        return name
    try:
        from . import jy_effects as E
        cand = E.install_dir().joinpath("Resources", name + (".exe" if os.name == "nt" else ""))
        if cand.is_file():
            return str(cand)
    except Exception:  # noqa: BLE001 - 没装剪映或没带工具
        pass
    return name


def probe_media(path):
    """(宽, 高, 素材时长微秒, 有无音轨)。图片用 PIL，音视频用 ffprobe（PATH 或剪映自带）。竖拍带旋转信息的视频已换成显示尺寸；
    纯音频宽高为 0。"""
    p = str(path)
    if os.path.splitext(p)[1].lower() in _IMG_EXT:
        from PIL import Image
        with Image.open(p) as im:
            return im.size[0], im.size[1], _PHOTO_US, False
    import json
    import subprocess
    out = subprocess.run([media_tool("ffprobe"), "-v", "error", "-show_streams", "-show_format", "-of", "json", p],
                         capture_output=True, text=True, encoding="utf-8", timeout=30)
    if out.returncode != 0:
        raise RuntimeError("ffprobe 失败: %s" % out.stderr.strip()[:200])
    info = json.loads(out.stdout)
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    has_audio = any(s.get("codec_type") == "audio" for s in info.get("streams", []))
    if not v:
        if has_audio:  # 纯音频：宽高记 0
            w = h = 0
        else:
            raise ValueError("不是视频/音频/图片: %s" % path)
    else:
        w, h = int(v["width"]), int(v["height"])
        rot = 0
        for side in v.get("side_data_list", []) or []:
            rot = int(side.get("rotation", rot))
        if rot in (90, 270, -90, -270):
            w, h = h, w
    dur = float((info.get("format") or {}).get("duration") or (v or {}).get("duration") or 0)
    return w, h, us(dur), has_audio


def add_media_clip(d, path, start, duration, src_start=0, src_dur=None, track=None, volume=0.0, name=None):
    """加视频/图片片段（B-roll、插卡）。path=本地媒体文件；duration=时间线时长（微秒）；
    src_start/src_dur=取素材的哪一段（图片不用给，默认撑满）。track 不给=新建叠加视频轨（flag=2）。
    volume=0 静音。返回段。Draft.save 默认同步新素材到工程素材库。"""
    from .segment_builder import add_companion_materials, build_video_segment, new_flag2_track
    if track is not None:
        track = _track(d, track)
    path = str(path).replace("\\", "/")
    is_photo = os.path.splitext(path)[1].lower() in _IMG_EXT
    w, h, media_dur, has_audio = probe_media(path)
    if track is not None and (track.get('type') not in ('video','mixed') or track_state(d,track)['lock']):
        raise ValueError('视频目标轨道类型不符或已锁定')
    if start<0 or duration<=0 or src_start<0 or not w or not h:
        raise ValueError('取材范围或画面尺寸无效')
    if volume < 0:
        raise ValueError('volume 是 0~1 的线性音量（0=静音），要按 dB 设请用 set_volume_db')
    if not is_photo and (src_start>=media_dur or (src_dur is not None and
            (src_dur<=0 or src_start+src_dur>media_dur))):
        raise ValueError('取材范围超出视频时长')
    if is_photo:
        src_dur = src_dur or duration
    else:
        src_dur = src_dur or min(int(duration), media_dur - int(src_start))
    mats = d.setdefault("materials", {})
    vm = {"id": new_id(), "type": "photo" if is_photo else "video", "duration": media_dur, "path": path,
          "width": w, "height": h, "category_name": "local", "material_id": "",
          "material_name": name or os.path.basename(path), "crop": {}, "stable": {"time_range": {}},
          "matting": {"path": ""}, "video_algorithm": {"path": "", "story_video_modify_video_config": {}},
          "is_unified_beauty_mode": True, "is_set_beauty_mode": True,
          "local_material_id": str(uuid.uuid4()).lower(), "beauty_face_auto_preset": {},
          "video_mask_stroke": {"resource_id": "", "path": "", "type": ""}, "video_mask_shadow": {"resource_id": "", "path": ""}}
    if not has_audio:
        vm["has_audio"] = False
    mats.setdefault("videos", []).append(vm)
    if track is None:
        track = new_flag2_track()
        if d.get("mixed_track_mode_on"):  # 素材混排工程里非音频轨的 type 都记 mixed
            track["type"] = "mixed"
        d["tracks"].append(track)
    refs = add_companion_materials(mats)
    seg = build_video_segment(vm["id"], refs, 0, 1, volume=volume)
    seg["target_timerange"] = {"start": int(start), "duration": int(duration)}
    seg["source_timerange"] = {"duration": int(src_dur)}
    if src_start:
        seg["source_timerange"]["start"] = int(src_start)
    track["segments"].append(seg)
    recalc_duration(d)
    return seg


def add_audio_clip(d, path, start, duration, src_start=0, volume_db=0.0, name=None, track=None,
                   fade_in=None, fade_out=None, loop=False):
    """加音频片段（BGM/音效/配音）。path=本地音频文件；duration=时间线时长（微秒）；
    src_start=从素材哪一刻开始用；volume_db 用完调 set_volume_db 的同一套 dB。
    track 不给=放到最后一条 audio 轨的空位上，没有 audio 轨就新建。返回段（loop 时是第一段）。
    素材比要的时长短：段长照给，但只有素材那么长有声音，后面是无声的空段（剪映原样保留，波形到素材末尾就没了）。
    要真铺满给 loop=True：首尾相接循环，后面各遍从素材开头取；淡入只加第一遍、淡出只加最后一遍。
    Draft.save 默认同步新素材到工程素材库。"""
    from .templates import default_sound_channel, default_speed, default_vocal_sep
    if track is not None:
        track = _track(d, track)
    path = str(path).replace("\\", "/")
    _, _, media_dur, has_audio = probe_media(path)
    if not has_audio:
        raise ValueError("文件里没有音轨: %s" % path)
    start, duration, src_start = int(start), int(duration), int(src_start)
    if start<0 or duration<=0 or src_start<0:
        raise ValueError('无效的音频时间范围')
    if track is not None and (track.get('type')!='audio' or track_state(d,track)['lock']):
        raise ValueError('音频目标轨道类型不符或已锁定')
    span = media_dur - src_start
    if span <= 0:
        raise ValueError("素材不够长: 从 %.2fs 起已经没有内容" % (src_start / float(US)))
    rid = str(uuid.uuid4())
    mats = d.setdefault("materials", {})
    am = {"id": new_id(), "type": "extract_music", "name": name or os.path.basename(path), "duration": media_dur,
          "path": path, "category_name": "local", "music_id": rid, "resource_id": rid,
          "local_material_id": str(uuid.uuid4()), "similiar_music_info": {}, "tts_benefit_info": {"benefit_type": "none"}}
    mats.setdefault("audios", []).append(am)
    refs = []  # 伴生素材：speed / sound_channel / vocal_sep（音频段不要 canvas）+ placeholder_info
    for factory, key in ((default_speed, "speeds"), (default_sound_channel, "sound_channel_mappings"),
                         (default_vocal_sep, "vocal_separations")):
        obj = factory()
        refs.append(obj["id"])
        mats.setdefault(key, []).append(obj)
    ph = {"id": new_id(), "type": "placeholder_info", "meta_type": "none"}
    mats.setdefault("placeholder_infos", []).append(ph)
    v = 10 ** (float(volume_db) / 20.0)
    if track is None:
        audio_tracks = [t for t in tracks_of(d,"audio") if not track_state(d,t)["lock"]]
        free = [t for t in audio_tracks if not t["segments"] or
                all((s.get("target_timerange") or {}).get("start", 0) + (s.get("target_timerange") or {}).get("duration", 0) <= start
                    or start + duration <= (s.get("target_timerange") or {}).get("start", 0) for s in t["segments"])]
        track = free[-1] if free else None
    if track is None:
        track = {"id": new_id(), "type": "audio", "segments": [], "is_default_name": True}
        d["tracks"].append(track)
    first, seg = None, None
    pos, left, s0, span0 = start, duration, src_start, span
    while True:  # 不循环只走一遍；loop=True 时素材用完就从头再来，直到铺满
        take = min(span0, left)
        seg = {"id": new_id(), "material_id": am["id"], "render_timerange": {}, "responsive_layout": {},
               "source": "segmentsourcenormal", "extra_material_refs": [refs[0], ph["id"], refs[1], refs[2]],
               "source_timerange": {"duration": take}, "target_timerange": {"start": pos, "duration": take if loop else left},
               "volume": v, "last_nonzero_volume": v,
               "enable_lut": False, "enable_adjust": False, "enable_hsl": False, "enable_adjust_mask": False}
        if s0:
            seg["source_timerange"]["start"] = s0
        track["segments"].append(seg)
        first = first or seg
        if not loop or left - take <= 0:
            break
        pos, left, s0, span0 = pos + take, left - take, 0, media_dur
    track["segments"].sort(key=lambda s: s["target_timerange"].get("start", 0))
    recalc_duration(d)
    if fade_in is not None or fade_out is not None:
        set_fade(d, first, fade_in, fade_out if first is seg else None)
        if first is not seg:
            set_fade(d, seg, None, fade_out)
    return first


def finalize(d):
    """收尾：重算全片时长，并把每段的 track_render_index 刷成轨道序号（剪映保存时也是这么写的）。"""
    for i, t in enumerate(d.get("tracks", [])):
        for s in t.get("segments", []):
            if i:
                s["track_render_index"] = i
            else:
                s.pop("track_render_index", None)
    return recalc_duration(d)
