# -*- coding: utf-8 -*-
"""
剪映本地缓存资源。使用 config/jianying_resource_templates.json 匹配当前用户已下载的资源。

约定同 lib.jy_ops：只操作纯 dict；时间微秒；`seg` 可传段 dict 或 id 前缀。
"""
import copy
import glob
import json
import os
import plistlib
import re
import sys
from pathlib import Path

from .jy_ops import (US, _attach, _detach, _fix_anim, _one, _ref_count, _seg, canvas_size,
                     finalize, get_ref, mat_index, new_id, recalc_duration, ref_materials, track_kind, tracks_of)


class ResourceMissing(RuntimeError):
    """本机没有该资源缓存，或名称不认识。"""

    def __init__(self, kind, name, available):
        self.kind, self.name, self.available = kind, name, available
        super().__init__("资源 %s/%s 本机不可用（未下载或名称不符）。本机可用的：%s" % (
            kind, name, "、".join(available) or "（无）"))


# ---------------------------------------------------------------- 环境
def _version_key(text):
    return tuple(int(x) for x in re.findall(r"\d+", text or "")[:3]) or (0,)


def _mac_bundles():
    """本机所有剪映专业版.app（官网版和 Mac App Store 版都叫 VideoFusion-macOS，个别版本叫"剪映专业版"），
    按 (版本号, 是否带后台渲染组件) 排序。官网版带 Frameworks/bun + videoeditor_addon.node，preview 要用。"""
    found = []
    for root in ("/Applications", os.path.expanduser("~/Applications")):
        for pattern in ("VideoFusion-macOS*.app", "JianyingPro*.app", "剪映专业版*.app", "剪映*.app"):
            for app in glob.glob(os.path.join(root, pattern)):
                contents = Path(app) / "Contents"
                if not (contents / "Resources" / "MixMode").is_dir():
                    continue
                try:
                    ver = plistlib.loads((contents / "Info.plist").read_bytes()).get("CFBundleShortVersionString") or ""
                except Exception:  # noqa: BLE001 - 坏掉的 Info.plist 当作 0 版
                    ver = ""
                renderer = ((contents / "Frameworks" / "bun").is_file()
                            and (contents / "Frameworks" / "videoeditor_addon.node").is_file())
                found.append((_version_key(ver), renderer, contents, ver))
    return sorted(found, key=lambda r: (r[0], r[1]))


def install_dir():
    """当前剪映安装目录（其下都有 Resources/）：Windows 是 …/JianyingPro/<版本>，macOS 是
    /Applications/VideoFusion-macOS.app/Contents。都取版本号最高的；可用环境变量 JIANYING_INSTALL 覆盖
    （Windows 指到版本目录，macOS 指到 .app/Contents）。macOS 同版本有多个副本时优先带后台渲染组件的官网版。"""
    p = os.environ.get("JIANYING_INSTALL")
    if p:
        return Path(p)
    if sys.platform == "darwin":
        bundles = _mac_bundles()
        if not bundles:
            raise FileNotFoundError("找不到剪映专业版（/Applications/VideoFusion-macOS.app），可用环境变量 JIANYING_INSTALL 指定其 Contents 目录")
        return bundles[-1][2]
    best = None
    for root in (r"D:\Program Files (x86)\JianyingPro", r"C:\Program Files (x86)\JianyingPro",
                 r"C:\Program Files\JianyingPro", r"D:\Program Files\JianyingPro"):
        for v in glob.glob(os.path.join(root, "*", "Resources", "MixMode")):
            ver = os.path.basename(os.path.dirname(os.path.dirname(v)))
            key = _version_key(ver)
            if best is None or key > best[0]:
                best = (key, Path(v).parent.parent)
    if best is None:
        raise FileNotFoundError("找不到剪映安装目录（…/JianyingPro/<版本>/Resources），可用环境变量 JIANYING_INSTALL 指定")
    return best[1]


def mac_renderer_dir():
    """macOS 带后台渲染组件（Frameworks/bun + videoeditor_addon.node）的 .app/Contents；没有返回 None。"""
    if sys.platform != "darwin":
        return None
    p = os.environ.get("JIANYING_INSTALL")
    if p:
        return Path(p) if ((Path(p) / "Frameworks" / "bun").is_file()) else None
    bundles = [b for b in _mac_bundles() if b[1]]
    return bundles[-1][2] if bundles else None


def user_data_dir():
    if os.environ.get("JIANYING_USER_DATA"):
        return Path(os.environ["JIANYING_USER_DATA"])
    if sys.platform == "darwin":
        return Path.home() / "Movies" / "JianyingPro" / "User Data"
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home()/"AppData"/"Local")
    default = local / "JianyingPro" / "User Data"
    normal = Path.home()/"AppData"/"Local"/"JianyingPro"/"User Data"
    return default if default.is_dir() or not normal.is_dir() else normal


_VER_RE = re.compile(r"JianyingPro[\\/][0-9][0-9.]*[\\/]Resources[\\/]", re.I)
_UD_RE = re.compile(r"[A-Za-z]:[\\/]Users[\\/][^\\/]+[\\/]AppData[\\/]Local[\\/]JianyingPro[\\/]User Data[\\/]", re.I)
# macOS：安装目录在 .app/Contents/Resources，用户目录在 ~/Movies/JianyingPro/User Data
_MAC_VER_RE = re.compile(r"^.*?/(?:VideoFusion-macOS|JianyingPro|剪映专业版|剪映)[^/]*/Contents/Resources/", re.I)
_MAC_UD_RE = re.compile(r"^/Users/[^/]+/Movies/JianyingPro/User Data/")


def rebase_path(p):
    """历史模板里的路径 → 当前安装版本 / 当前用户目录（Windows 和 macOS 的旧路径都能换）。## 开头的工程内占位符原样保留。"""
    if not p or p.startswith("##"):
        return p
    q = str(p).replace("\\", "/")
    if q.startswith("@JY_USER@/"):
        return user_data_dir().as_posix().rstrip("/") + "/" + q.removeprefix("@JY_USER@/")
    if q.startswith("@JY_INSTALL@/"):
        return install_dir().as_posix().rstrip("/") + "/" + q.removeprefix("@JY_INSTALL@/")
    q = _MAC_UD_RE.sub(user_data_dir().as_posix() + "/", q)
    q = _UD_RE.sub(user_data_dir().as_posix() + "/", q)
    if _MAC_VER_RE.search(q):
        q = _MAC_VER_RE.sub(lambda _: install_dir().joinpath("Resources").as_posix() + "/", q)
    if _VER_RE.search(q):
        q = re.sub(r"^.*?JianyingPro/[0-9][0-9.]*/Resources/",lambda _: install_dir().joinpath("Resources").as_posix()+"/",q,flags=re.I)
    return q


def system_font_dirs():
    """系统与剪映自带的字体目录：Windows 是 C:/Windows/Fonts 和用户字体目录；macOS 是 /System/Library/Fonts、
    /Library/Fonts、~/Library/Fonts 和剪映 .app/Contents/Resources/Font。"""
    if sys.platform == "darwin":
        home = Path.home()
        dirs = [Path("/System/Library/Fonts"), Path("/Library/Fonts"), home/"Library"/"Fonts"]
        try:
            app = install_dir()/"Resources"/"Font"
            dirs += [app, app/"SystemFont", app/"Effect"]
        except Exception:  # noqa: BLE001 - 没装剪映就只列系统字体
            pass
        return dirs
    system=Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'
    user=Path(os.environ.get('LOCALAPPDATA',Path.home()/'AppData/Local'))/'Microsoft/Windows/Fonts'
    try:
        dirs=[system,user,install_dir()/"Resources"/"Font"]
    except Exception:  # noqa: BLE001
        dirs=[system,user]
    return dirs


_WIN_FONT_RE = re.compile(r"^[A-Za-z]:[\\/]Windows[\\/]Fonts[\\/]", re.I)


def _find_font(path):
    """按文件名在本机字体目录里找（Windows 的 C:/Windows/Fonts/X.ttf 换成 Mac/本机同名文件）。"""
    base = os.path.basename(str(path).replace("\\", "/"))
    if not base:
        return None
    for folder in system_font_dirs():
        cand = folder/base
        if cand.is_file():
            return cand.as_posix()
        low = base.lower()
        try:
            for p in folder.iterdir():
                if p.is_file() and p.name.lower() == low:
                    return p.as_posix()
        except OSError:
            pass
    return None


def resolve_path_for_machine(raw, rid=""):
    """把另一台机器上的资源路径换成这台机器上能找到的位置（Windows↔macOS 互拷工程、或换过用户名/版本号时用）。
    依次试：按模式换算到本机的安装目录 / 用户目录 → 按 resource_id 到缓存目录找 → 字体按文件名找。
    分号分隔的多段路径逐段处理。返回 (路径, 是否全部找到)；找不到的段保留换算后的路径。"""
    if not raw or raw.startswith("##") or raw.startswith("@"):
        return raw, True
    out, ok = [], True
    for part in str(raw).replace("\\", "/").split(";"):
        new = rebase_path(part)
        if os.path.exists(new):
            out.append(new)
            continue
        if "/Cache/effect/" in new or "/Cache/artistEffect/" in new:
            # 先按素材自己的 resource_id 找；同包的不同效果常共用一个目录，再按路径里带的 id 找一次
            hit = _CACHE_RE.search(new)
            for maybe in (rid, hit.group(1) if hit else ""):
                if maybe:
                    alt, found = _resolve_part(new, maybe)
                    if found:
                        out.append(alt)
                        break
            else:
                maybe = None
            if maybe is not None:
                continue
        if _WIN_FONT_RE.match(part) or new.lower().endswith((".ttf", ".otf", ".ttc")):
            hit = _find_font(new)
            if hit:
                out.append(hit)
                continue
        out.append(new)
        ok = False
    return ";".join(out), ok


def path_exists(p):
    """分号分隔的多段路径全部存在才算存在。"""
    if not p:
        return False
    return all(x.startswith("##") or os.path.exists(x) for x in str(p).split(";") if x)


_CACHE_RE = re.compile(r"Cache/effect/(\d+)/([0-9A-Za-z]+)")


def _editable_ref(d,seg,category,kind=None):
    from .native import _isolate
    m=get_ref(d,seg,category,kind)
    return _isolate(d,_seg(d,seg),category,m) if m is not None else None

def _resolve_part(part, rid):
    """单段路径：存在就用；不存在再按 resource_id 去 Cache/effect/<id>/ 下找。"""
    if not part or part.startswith("##") or os.path.exists(part):
        return part, True
    base = user_data_dir() / "Cache" / "effect" / rid
    if not rid or not base.is_dir():
        return part, False
    m = _CACHE_RE.search(part)
    if m and (base / m.group(2) / "config.json").exists():
        return (base / m.group(2)).as_posix(), True
    cands = [x for x in base.iterdir() if (x / "config.json").exists()]
    return (cands[0].as_posix(), True) if len(cands) == 1 else (part, False)


def resolve_resource_path(t):
    """资源路径"按 id 优先"解析，返回 (路径, 是否可用)。剪映以 resource_id 认资源——path 写错（旧版本目录、
    甚至不存在的目录）它也能认出来，并在保存时自愈成 Cache/effect/<resource_id>/<hash>（2026-12-06 实测）。
    所以模板路径不存在时，再按 resource_id 去缓存里找：同 hash 的那一层，或该 id 目录下唯一的一层。"""
    rid = str(t.get("resource_id") or t.get("effect_id") or "")
    parts = [_resolve_part(rebase_path(x), rid) for x in str(t.get("path") or "").split(";") if x]
    if not parts:
        return "", True
    return ";".join(p for p, _ in parts), all(ok for _, ok in parts)


# ---------------------------------------------------------------- 模板目录
_TEMPLATES = None


def templates():
    global _TEMPLATES
    if _TEMPLATES is None:
        p = Path(__file__).resolve().parent.parent / "config" / "jianying_resource_templates.json"
        _TEMPLATES = json.loads(p.read_text(encoding="utf-8"))
    return _TEMPLATES


def _ok(row, want):
    return all(row["template"].get(k) == v for k, v in want.items())


def resources(kind, want=None):
    """本机已缓存、可直接写入的资源名（去重）。want 过滤字段，如 {"type": "in"}。"""
    out = []
    for r in templates().get(kind, []):
        if r.get("name") and _ok(r, want or {}) and r["name"] not in out and resolve_resource_path(r["template"])[1]:
            out.append(r["name"])
    return out


def resource(kind, name, want=None):
    """按名称取资源模板（深拷贝、去 id/request_id/_ 开头字段、路径按 id 优先重定基）。本机无缓存抛 ResourceMissing。"""
    want = want or {}
    rows = [r for r in templates().get(kind, []) if r.get("name") == name and _ok(r, want)]
    t = None
    for r in rows:
        p, ok = resolve_resource_path(r["template"])
        if ok:
            t = copy.deepcopy(r["template"])
            break
    if t is None:
        raise ResourceMissing(kind, name, resources(kind, want))
    for k in [k for k in t if k.startswith("_") or k in ("id", "request_id")]:
        t.pop(k, None)
    t["path"] = resolve_resource_path(t)[0]
    if t.get("lumi_hub_path"):
        t["lumi_hub_path"] = ";".join(rebase_path(x) for x in t["lumi_hub_path"].split(";"))
    return t


def _cached_effect(res_id, hash_name):
    """Cache/effect/<res_id>/<hash>；hash 对不上时目录里只有一个候选就用它。"""
    base = user_data_dir() / "Cache" / "effect" / res_id
    p = base / hash_name
    if p.exists():
        return p.as_posix(), True
    if base.is_dir():
        cands = [x for x in base.iterdir() if not x.name.endswith(".txt")]
        if len(cands) == 1:
            return cands[0].as_posix(), True
    return p.as_posix(), False


# ---------------------------------------------------------------- 混合模式
_MIX_NAME = {"滤色": "color_filter", "变亮": "bright_en", "变暗": "dark_en", "叠加": "over_lay", "强光": "glare_pc",
             "柔光": "soft_light", "线性加深": "linear_deepening", "颜色加深": "darken_color",
             "颜色减淡": "color_dodge", "正片叠底": "multiply_blend_mode"}


def mix_modes():
    """{中文名: {effect_id, resource_id, path}}，来自安装目录 Resources/MixMode/MixMode.json。"""
    src = install_dir() / "Resources" / "MixMode" / "MixMode.json"
    by_id = {r.get("nameId"): r for r in json.loads(src.read_text(encoding="utf-8")).get("resourceList", [])}
    out = {}
    for cn, nid in _MIX_NAME.items():
        r = by_id.get(nid)
        if r:
            out[cn] = {"effect_id": str(r["effectId"]), "resource_id": str(r["resourceId"]),
                       "path": (src.parent / r["path"]).as_posix()}
    return out


def set_blend(d, seg, name):
    """混合模式（画面›基础›混合）。"""
    seg = _seg(d, seg)
    info = mix_modes().get(name)
    if not info:
        raise ValueError("未知混合模式 %r，可用：%s" % (name, "、".join(mix_modes())))
    old = get_ref(d, seg, "effects", "mix_mode")
    if old is not None:
        _detach(d, seg, old)
    return _attach(d, seg, "effects", {
        "id": new_id(), "effect_id": info["effect_id"], "resource_id": info["resource_id"], "name": name,
        "type": "mix_mode", "sub_type": "none", "path": info["path"], "value": 1.0,
        "color_match_info": {}, "multi_language_current": "", "beauty_face_auto_retouch_info": {}})


def clear_blend(d, seg):
    """混合模式恢复"正常"。"""
    old = get_ref(d, seg, "effects", "mix_mode")
    if old is not None:
        _detach(d, _seg(d, seg), old)


# ---------------------------------------------------------------- 描边 / 阴影
_STROKE = ("7564724274448157995", "5d972968d38b8fbf8dfd57afe248bf97")
_SHADOW = ("7564727861634944292", "a16293a01d4e7980b953406fd06358bb")


def set_stroke(d, seg, color=(1.0, 0.0, 0.0), size=0.1, opacity=1.0):
    """描边·单层描边。color=(R,G,B) 0~1；size/opacity 0~1（面板值÷100）。"""
    seg = _seg(d, seg)
    path, ok = _cached_effect(*_STROKE)
    if not ok:
        raise ResourceMissing("video_stroke", "单层描边", [])
    m = _editable_ref(d, seg, "video_strokes")
    if m is None:
        m = _attach(d, seg, "video_strokes", {"id": new_id(), "type": "video_stroke"})
    mid = m["id"]
    m.clear()
    m.update({"id": mid, "type": "video_stroke", "enable_video_stroke": True, "resource_id": _STROKE[0],
              "source_platform": 1, "resource_name": "单层描边", "path": path,
              "color": [1.0, float(color[0]), float(color[1]), float(color[2])],
              "adjust_params": [{"name": "min_scale", "value": 320.0},
                                {"name": "effects_adjust_size", "value": float(size)},
                                {"name": "effects_adjust_alpha", "value": float(opacity)}]})
    return m


def clear_stroke(d, seg):
    """取消勾选描边（素材缩回 {id,type}，与剪映一致）。"""
    m = _editable_ref(d, seg, "video_strokes")
    if m is not None:
        mid = m["id"]
        m.clear()
        m.update({"id": mid, "type": "video_stroke"})


def set_shadow(d, seg, color="#000000", opacity=0.6, distance=0.25, angle=45.0, blur=0.4):
    """阴影。distance/blur 0~1（面板值÷100）；angle 度；color '#RRGGBB'。"""
    seg = _seg(d, seg)
    path, ok = _cached_effect(*_SHADOW)
    if not ok:
        raise ResourceMissing("video_shadow", "阴影", [])
    m = _editable_ref(d, seg, "video_shadows")
    if m is None:
        m = _attach(d, seg, "video_shadows", {"id": new_id(), "type": "video_shadow"})
    mid = m["id"]
    m.clear()
    m.update({"id": mid, "type": "video_shadow", "enable_video_shadow": True, "resource_id": _SHADOW[0],
              "source_platform": 1, "resource_name": "阴影", "path": path, "color": color,
              "alpha": float(opacity), "distance": float(distance), "angle": float(angle),
              "ambiguity": float(blur)})
    return m


def clear_shadow(d, seg):
    """取消勾选阴影。"""
    m = get_ref(d, seg, "video_shadows")
    if m is not None:
        _detach(d, _seg(d, seg), m)


# ---------------------------------------------------------------- 动画
ANIM_KINDS = {"in": "入场", "out": "出场", "loop": "循环", "combo": "组合"}


def animation_names(kind="in", panel="video"):
    """本机可用的动画名。panel: video / text / sticker；None = 不分面板。
    视频片段的动画只认 panel=video 的（本机缓存：入场 10 个、出场 3 个、组合 1 个"缩放"、循环暂无）；
    不带 panel 的老模板是文字/贴纸动画（material_type=sticker），往 191 工程的视频段上写还没验证过。"""
    kind = "group" if kind=="combo" else kind
    if panel=='text':
        return list(dict.fromkeys(resources('animation',{'type':kind,'panel':'text'})+
                                  resources('animation',{'type':kind,'panel':'','material_type':'sticker'})))
    return resources("animation", {"type": kind} if panel is None else {"type": kind, "panel": panel})


def set_animation(d, seg, kind, name, duration=None, panel="video"):
    """动画。kind: in（入场）/out（出场）/loop（循环）/combo（组合）。
    duration=时间线时长（微秒）；不给则用模板时长。同一类动画重复设置=替换。"""
    seg = _seg(d, seg)
    if kind not in ANIM_KINDS:
        raise ValueError("kind 只能是 %s" % "/".join(ANIM_KINDS))
    kind = "group" if kind=="combo" else kind
    if panel=='text' and name not in resources('animation',{'type':kind,'panel':'text'}):
        an=resource('animation',name,{'type':kind,'panel':'','material_type':'sticker'})
    else:
        an = resource("animation", name, {"type": kind, "panel": panel})
    m = _editable_ref(d, seg, "material_animations")
    if m is None:
        m = _attach(d, seg, "material_animations", {"id": new_id(), "type": "sticker_animation", "animations": []})
    anims = m.setdefault("animations", [])
    anims[:] = [a for a in anims if a.get("type") != kind]
    an["id"] = str(an.get("resource_id") or "")
    if duration is not None:
        an["duration"] = int(duration)
    anims.append(an)
    order = {"in": 0, "loop": 1, "out": 2, "group": 3}
    anims.sort(key=lambda a: order.get(a.get("type"), 9))
    _fix_anim(d, seg)
    return an


def clear_animation(d, seg, kind=None):
    """清除动画；kind=None 清全部。空了素材缩回 {id,type}（与剪映一致）。"""
    seg = _seg(d, seg)
    m = _editable_ref(d, seg, "material_animations")
    if m is None:
        return
    anims = m.setdefault("animations", [])
    kind = "group" if kind=="combo" else kind
    if kind is None:
        anims.clear()
    else:
        anims[:] = [a for a in anims if a.get("type") != kind]
    if not anims:
        mid = m["id"]
        m.clear()
        m.update({"id": mid, "type": "sticker_animation"})


# ---------------------------------------------------------------- 转场
def set_transition(d, seg, name, duration=None):
    """转场：加在"前一个"片段（seg）的尾部，与下一个片段交接。duration 微秒（不给用模板时长）。"""
    seg = _seg(d, seg)
    tpl = resource("transition", name)
    m = _editable_ref(d, seg, "transitions", "transition")
    if m is None:
        m = _attach(d, seg, "transitions", {"id": new_id()})
    mid = m["id"]
    m.clear()
    m.update({"id": mid, "type": "transition", "name": name,
              "effect_id": str(tpl.get("effect_id") or tpl.get("resource_id")),
              "resource_id": str(tpl.get("resource_id")),
              "third_resource_id": str(tpl.get("third_resource_id") or "0"), "source_platform": 1,
              "path": tpl["path"], "duration": int(duration or tpl.get("duration") or 500000),
              "is_overlap": True, "category_id": str(tpl.get("category_id") or ""),
              "category_name": tpl.get("category_name") or ""})
    return m


def clear_transition(d, seg):
    """去掉加在该段尾部的转场。"""
    m = get_ref(d, _seg(d, seg), "transitions", "transition")
    if m is not None:
        _detach(d, _seg(d, seg), m)


# ---------------------------------------------------------------- 轨道小工具
def _range_free(track, start, dur):
    for s in track["segments"]:
        tr = s.get("target_timerange") or {}
        s0 = tr.get("start", 0)
        if s0 < start + dur and start < s0 + tr.get("duration", 0):
            return False
    return True


def _new_track(d, type_):
    """新轨道插到类型该在的位置：adjust/filter/effect 紧跟视频轨之后，text 再后，其余追加到末尾。
    "素材混排"工程里剪映把非音频轨的 type 都记成 mixed（非主轨再带 flag=2），这里照做。"""
    rank = {"video": 0, "mixed": 0, "adjust": 1, "filter": 1, "effect": 1, "text": 2, "sticker": 3, "audio": 4}
    want = rank.get(type_, 4)
    pos = len(d["tracks"])
    for i, t in enumerate(d["tracks"]):
        if rank.get(track_kind(d, t), 4) > want:
            pos = i
            break
    mixed = bool(d.get("mixed_track_mode_on")) and type_ != "audio"
    track = {"id": new_id(), "type": "mixed" if mixed else type_, "segments": []}
    if mixed:
        track["flag"] = 2  # 这里新建的都是叠加层的轨（调节/滤镜/文字…）
    d["tracks"].insert(pos, track)
    return track


def _free_track(d, type_, start, dur):
    """找一条同类型轨道能容纳 [start, start+dur)；没有就新建。tracks_of 已兼容"素材混排"（按段素材判断类型）。"""
    for t in tracks_of(d, type_):
        if not (t.get("attribute",0)&4) and _range_free(t, start, dur):
            return t
    return _new_track(d, type_)


def _track_seg(d, track, start, dur, material_id, render_index=None):
    seg = {"id": new_id(), "target_timerange": {"start": int(start), "duration": int(dur)}, "render_timerange": {},
           "material_id": material_id, "responsive_layout": {}, "source": "segmentsourcenormal"}
    if render_index is not None:
        seg["render_index"] = render_index
        seg.update({"enable_lut": False, "enable_adjust": False, "enable_hsl": False, "enable_adjust_mask": False})
    track["segments"].append(seg)
    track["segments"].sort(key=lambda s: s["target_timerange"].get("start", 0))
    return seg


def remove_clip(d, seg):
    """删除 adjust/filter 这类"轨道级效果片段"及其专属素材。"""
    track, seg = next((t, s) for t in d["tracks"] for s in t["segments"] if s is _seg(d, seg))
    track["segments"].remove(seg)
    hit = mat_index(d).get(seg.get("material_id"))
    if hit and _ref_count(d, seg["material_id"]) == 0:
        d["materials"][hit[0]].remove(hit[1])
    recalc_duration(d)


# ---------------------------------------------------------------- 滤镜
def filter_names():
    return resources("filter")


def add_filter(d, name, start, duration=3 * US, intensity=1.0):
    """滤镜：在 filter 轨加一段（作用于该时间范围内的全部画面）。默认 3s。返回段。"""
    tpl = resource("filter", name)
    fx = {"id": new_id(), "effect_id": str(tpl.get("effect_id") or tpl.get("resource_id")),
          "resource_id": str(tpl.get("resource_id")), "third_resource_id": "0", "name": name,
          "type": "filter", "sub_type": "none", "path": tpl["path"], "value": float(intensity),
          "category_id": str(tpl.get("category_id") or ""), "category_name": tpl.get("category_name") or "",
          "source_platform": 1, "color_match_info": {}, "multi_language_current": "",
          "beauty_face_auto_retouch_info": {}}
    d.setdefault("materials", {}).setdefault("effects", []).append(fx)
    track = _free_track(d, "filter", start, duration)
    seg = _track_seg(d, track, start, duration, fx["id"], render_index=10000)
    finalize(d)
    return seg


def set_filter_intensity(d, seg, intensity):
    """滤镜强度 0~1（filter 轨上的段）。"""
    seg = _seg(d, seg)
    cat,m=mat_index(d)[seg['material_id']]
    if m.get('type')!='filter' or not 0<=intensity<=1:
        raise ValueError('需要滤镜片段，强度范围 0~1')
    from .native import _isolate
    _isolate(d,seg,cat,m)['value']=float(intensity)


def remove_filter(d, seg):
    """删除滤镜段。"""
    remove_clip(d, seg)


# ---------------------------------------------------------------- 调节
ADJUST_RES = "7416258989467374091"
# 调节类素材（调节/HSL/曲线/色轮/LUT）共用的资源包 id。开了"浮点链路"剪映会整体换成另一个包（GUI 实测）
ADJUST_BUNDLES = {
    False: (ADJUST_RES, "9e1cfdca2b07a183049bfc9b5ed32895"),
    True: ("7460040331627598345", "f332e2f20de168f57e6814d22698f423"),
}

ADJUST_TYPES = {  # 中文名: (type, 面板值÷此数=存值, version)
    "亮度": ("brightness", 50, "v2"), "对比度": ("contrast", 50, "v3"), "饱和度": ("saturation", 50, "v1"),
    "自然饱和度": ("natural_saturation", 50, "v1"), "色温": ("temperature", 50, "v3"), "色调": ("tone", 50, "v3"),
    "锐化": ("sharpen", 100, "v1"), "清晰": ("clear", 100, None), "颗粒": ("particle", 100, "v2"),
    "褪色": ("fade", 100, None), "暗角": ("vignetting", 50, "v1"), "高光": ("highlight", 50, "v3"),
    "阴影": ("shadow", 50, "v3"), "白色": ("white", 50, None), "黑色": ("black", 50, None),
    "光感": ("light_sensation", 50, None),
}


def uses_float_render(d):
    """工程是否开了"浮点链路"（草稿设置›性能）。"""
    return bool((d.get("config") or {}).get("use_float_render"))


def adjust_bundle(d=None):
    """(资源包 id, 资源目录)。d=None 或没开浮点链路 = 普通包；目录取 <User Data>/Cache/effect/<id>/<hash>。"""
    res, h = ADJUST_BUNDLES[bool(d) and uses_float_render(d)]
    return res, _cached_effect(res, h)[0]


def _adjust_path(d=None):
    """调节/HSL/曲线/色轮/LUT 共用的资源目录。"""
    return adjust_bundle(d)[1]


def set_float_render(d, on):
    """浮点链路（草稿设置›属性）。开/关的同时把工程里所有调节类素材的 resource_id/path 换到对应的资源包，
    否则剪映按错的包找不到效果。project.json 的 config.use_float_render 也要同步：lib.jy_project.sync_project_config。"""
    on = bool(on)
    src, dst = ADJUST_BUNDLES[uses_float_render(d)], ADJUST_BUNDLES[on]
    cfg = d.setdefault("config", {})
    if on:
        cfg["use_float_render"] = True
    else:
        cfg.pop("use_float_render", None)
    n = 0
    if src != dst:
        old_dir, new_dir = _cached_effect(*src)[0], _cached_effect(*dst)[0]
        for items in (d.get("materials") or {}).values():
            for m in items or []:
                if not isinstance(m, dict):
                    continue
                touched = False
                for key in ("resource_id", "effect_id"):
                    if str(m.get(key, "")) == src[0]:
                        m[key] = dst[0]
                        touched = True
                for key in ("path", "lumi_hub_path"):
                    p = m.get(key)
                    if isinstance(p, str) and old_dir and (p == old_dir or p.startswith(old_dir + "/")):
                        m[key] = new_dir + p[len(old_dir):]
                        touched = True
                n += 1 if touched else 0
    return n


def adjust_clip(d, start, duration=None):
    """取覆盖时间 start 的"调节片段"；没有且给了 duration 就新建（默认同轨放不下会另开一条 adjust 轨）。"""
    for t in tracks_of(d, "adjust"):
        for s in t["segments"]:
            tr = s["target_timerange"]
            if tr.get("start", 0) <= start < tr.get("start", 0) + tr.get("duration", 0):
                return s
    if duration is None:
        raise KeyError("时间 %.3fs 处没有调节片段；新建请给 duration" % (start / float(US)))
    mats = d.setdefault("materials", {})
    cfg = d.setdefault("config", {})
    n = int(cfg.get("adjust_max_index", 1))  # 剪映用当前值命名，再 +1
    cfg["adjust_max_index"] = n + 1
    ph = {"id": new_id(), "name": "调整%d" % n, "type": "adjust"}
    mats.setdefault("placeholders", []).append(ph)
    track = _free_track(d, "adjust", start, duration)
    seg = _track_seg(d, track, start, duration, ph["id"])
    finalize(d)
    return seg


def _adjust_effect(d, typ, version):
    res, path = adjust_bundle(d)
    m = {"id": new_id(), "effect_id": res, "resource_id": res, "type": typ, "sub_type": "none",
         "path": path, "value": 0.0, "source_platform": 1, "color_match_info": {},
         "multi_language_current": "", "lumi_hub_path": path + "/lumi_hub_path",
         "beauty_face_auto_retouch_info": {}}
    if version:
        m["version"] = version
    return m


def set_adjust(d, start, values, duration=None, clip=None):
    """调节（亮度/对比度/饱和度/…，键见 ADJUST_TYPES，值为面板值 -50~50 或 -100~100）。
    作用于 [start, start+duration) 这一段"调节片段"；值为 0 = 去掉该项。"""
    seg = _seg(d, clip) if clip is not None else adjust_clip(d, start, duration)
    from .native import _isolate, _unlocked
    from .jy_ops import find_segment
    _unlocked(find_segment(d,seg)[0])
    for cn, val in values.items():
        if cn not in ADJUST_TYPES:
            raise ValueError("未知调节项 %r，可用：%s" % (cn, "、".join(ADJUST_TYPES)))
        typ, div, ver = ADJUST_TYPES[cn]
        m = get_ref(d, seg, "effects", typ)
        if abs(float(val)) < 1e-9:
            if m is not None:
                _detach(d, seg, m)
            continue
        if m is None:
            m = _attach(d, seg, "effects", _adjust_effect(d, typ, ver))
        _isolate(d,seg,"effects",m)["value"] = float(val) / div
    return seg


def get_adjust(d, clip):
    """{中文名: 面板值}。"""
    by_type = {v[0]: k for k, v in ADJUST_TYPES.items()}
    out = {}
    for cat, m in ref_materials(d, clip, "effects"):
        cn = by_type.get(m.get("type"))
        if cn:
            out[cn] = m.get("value", 0.0) * ADJUST_TYPES[cn][1]
    return out


def clear_adjust(d, clip):
    """清空调节片段上的所有效果素材（调节项/HSL/曲线/色轮/LUT）。"""
    seg = _seg(d, clip)
    cats = ("effects", "hsl", "color_curves", "primary_color_wheels")
    for cat, m in list(ref_materials(d, seg)):
        if cat in cats:
            _detach(d, seg, m)


# ---------------------------------------------------------------- LUT / HSL / 曲线 / 色轮
def lut_names():
    """本机可用的 LUT 名（<User Data>/Resources/Lut/<名>/<名>.cube）。"""
    base = user_data_dir() / "Resources" / "Lut"
    return sorted(p.stem for p in base.glob("*/*.cube")) if base.is_dir() else []


def set_lut(d, seg, cube, intensity=1.0):
    """LUT（调整›基础›LUT）。cube=lut_names() 里的名字；intensity 0~1。挂在视频段上。"""
    seg = _seg(d, seg)
    cube_path = user_data_dir() / "Resources" / "Lut" / cube / (cube + ".cube")
    if not cube_path.exists():
        raise ResourceMissing("lut", cube, lut_names())
    old = get_ref(d, seg, "effects", "lut")
    if old is not None:
        _detach(d, seg, old)
    res, path = adjust_bundle(d)
    return _attach(d, seg, "effects", {
        "id": new_id(), "effect_id": res, "resource_id": res, "name": cube_path.name,
        "type": "lut", "sub_type": "none", "path": cube_path.as_posix() + ";" + path,
        "value": float(intensity), "source_platform": 1, "color_match_info": {}, "multi_language_current": "",
        "lumi_hub_path": path + "/lumi_hub_path", "beauty_face_auto_retouch_info": {}})


def clear_lut(d, seg):
    """去掉 LUT。"""
    old = get_ref(d, seg, "effects", "lut")
    if old is not None:
        _detach(d, _seg(d, seg), old)


HSL_COLORS = {1: "红", 2: "橙", 3: "黄", 4: "绿", 5: "青", 6: "蓝", 7: "紫", 8: "洋红"}
_HSL_HEX = {1: "#FFE64444", 2: "#FFE69444", 3: "#FFF2F224", 4: "#FF45E644", 5: "#FF45E6E6",
            6: "#FF4595E6", 7: "#FF9545E6", 8: "#FFE644E6"}


def set_hsl(d, clip, color, hue=0, saturation=0, lightness=0):
    """HSL（调整›HSL）。color: 1~8 或 红/橙/黄/绿/青/蓝/紫/洋红；三个值都是面板值（约 -100~100），全 0=移除。"""
    seg = _seg(d, clip)
    n = color if isinstance(color, int) else {v: k for k, v in HSL_COLORS.items()}[color]
    m = next((x for c, x in ref_materials(d, seg, "hsl", "hsl") if x.get("hsl_color_type") == n), None)
    if not any((hue, saturation, lightness)):
        if m is not None:
            _detach(d, seg, m)
        return None
    res, path = adjust_bundle(d)
    if m is None:
        m = _attach(d, seg, "hsl", {"id": new_id(), "constant_material_id": new_id(), "hsl_color_type": n,
                                    "interacting": True, "version": "1", "type": "hsl", "resource_id": res,
                                    "source_platform": 1, "custom_color": _HSL_HEX[n]})
    m.update({"hue": int(hue), "saturation": int(saturation), "lightness": int(lightness),
              "path": path, "lumi_hub_path": path + "/lumi_hub_path", "resource_id": res})
    return m


def _handles(pts, smooth):
    """给锚点配控制点：smooth=True 用 Catmull-Rom→贝塞尔（平滑）；False 全部角点（折线）。"""
    n = len(pts)
    out = []
    for i, (x, y) in enumerate(pts):
        a = {"x": float(x), "y": float(y)}
        if not smooth or n < 2:
            l = r = dict(a)
        elif i == 0:
            l = dict(a)
            r = {"x": x + (pts[1][0] - x) / 3.0, "y": y + (pts[1][1] - y) / 3.0}
        elif i == n - 1:
            r = dict(a)
            l = {"x": x - (x - pts[i - 1][0]) / 3.0, "y": y - (y - pts[i - 1][1]) / 3.0}
        else:
            dx = (pts[i + 1][0] - pts[i - 1][0]) / 6.0
            dy = (pts[i + 1][1] - pts[i - 1][1]) / 6.0
            l = {"x": x - dx, "y": y - dy}
            r = {"x": x + dx, "y": y + dy}
        out.append({"anchor": a, "left_control": l, "right_control": r})
    return out


def set_curve(d, clip, channel, points, smooth=True):
    """曲线（调整›曲线）。channel: luma/red/green/blue；points=[(x,y)...] 0~1，首尾自动补 (0,0)/(1,1)。
    smooth=False 画折线。整体替换该通道。"""
    seg = _seg(d, clip)
    if channel not in ("luma", "red", "green", "blue"):
        raise ValueError("channel 只能是 luma/red/green/blue")
    pts = sorted((float(x), float(y)) for x, y in points)
    if pts[:1] != [(0.0, 0.0)]:
        pts.insert(0, (0.0, 0.0))
    if pts[-1:] != [(1.0, 1.0)]:
        pts.append((1.0, 1.0))
    res, path = adjust_bundle(d)
    m = _one(d, seg, "color_curves", "color_curves", lambda: {
        "id": new_id(), "type": "color_curves", "panel": "adjust_collection", "resource_id": res,
        "source_platform": 1, "path": path, "lumi_hub_path": path + "/lumi_hub_path",
        "luma": [], "red": [], "green": [], "blue": []})
    m[channel] = _handles(pts, smooth)
    return m


def set_wheels(d, clip, lift=None, gamma=None, gain=None, offset=None):
    """色轮（调整›色轮）。各轮给 {red, green, blue}（-1~1）。不动的不用传。"""
    seg = _seg(d, clip)
    res, path = adjust_bundle(d)
    m = _one(d, seg, "primary_color_wheels", "primary_color_wheels", lambda: {
        "id": new_id(), "type": "primary_color_wheels", "panel": "adjust_collection", "resource_id": res,
        "path": path, "lumi_hub_path": path + "/lumi_hub_path", "source_platform": 1,
        "lift": {}, "gamma": {}, "gain": {}, "offset": {}})
    for name, val in (("lift", lift), ("gamma", gamma), ("gain", gain), ("offset", offset)):
        if val is not None:
            m[name] = {k: float(v) for k, v in val.items()}
    return m


# ---------------------------------------------------------------- 蒙版 / 色度抠图
def mask_names():
    return resources("mask")


# 191 各形状的默认 config（GUI 实测）：线性只有 width（剪映一律归一成 0.28，给别的值保存后也会被改回）；
# 矩形/镜面/圆形 是"宽 540px、高 537.6px"
_MASK_DEFAULT = {"线性": {"width": 0.28}, "矩形": {"width": 0.5, "height": 0.28},
                 "镜面": {"width": 0.5, "height": 0.28}, "圆形": {"width": 0.5, "height": 0.28}}


def set_mask(d, seg, shape="线性", width=None, height=None, rotation=None, feather=None, x=None, y=None):
    """内置蒙版（画面›蒙版）。width/height=大小（像素，矩形/圆形才有）；rotation 度；feather 0~1（面板值÷100）；
    x/y=蒙版中心（像素，画布中心为原点）。不给的参数用剪映默认值——config 不能留空（宽高 0=整段不可见）。
    形状见 mask_names()。换形状=整体替换。"""
    seg = _seg(d, seg)
    tpl = resource("mask", shape)
    m = _editable_ref(d, seg, "common_mask", "mask")
    if m is None:
        m = _attach(d, seg, "common_mask", {"id": new_id()})
    mid = m["id"]
    m.clear()
    m.update({"id": mid, "type": "mask", "category": "video", "category_name": "基础", "category_id": "jichu",
              "resource_id": str(tpl["resource_id"]), "constant_material_id": new_id(), "name": shape,
              "resource_type": tpl.get("resource_type") or "", "path": tpl["path"],
              "config": dict(_MASK_DEFAULT.get(shape, {})), "text_config": {"align_type": 15}})
    w, h = canvas_size(d)
    if width is not None:
        m["config"]["width"] = float(width) / w
    if height is not None:
        m["config"]["height"] = float(height) / h
    if rotation is not None:
        m["config"]["rotation"] = float(rotation)
    if feather is not None:
        m["config"]["feather"] = float(feather)
    if x is not None:
        m["config"]["centerX"] = x / (w / 2.0)
    if y is not None:
        m["config"]["centerY"] = y / (h / 2.0)
    return m


def clear_mask(d, seg):
    """取消蒙版。"""
    m = get_ref(d, _seg(d, seg), "common_mask", "mask")
    if m is not None:
        _detach(d, _seg(d, seg), m)


def set_chroma(d, seg, color="#00d800ff", intensity=0.2):
    """色度抠图（画面›抠像›色度抠图）。color '#RRGGBBAA'；intensity 0~1。"""
    seg = _seg(d, seg)
    m = _editable_ref(d, seg, "chromas", "chroma")
    if m is None:
        m = _attach(d, seg, "chromas", {"id": new_id()})
    mid = m["id"]
    m.clear()
    m.update({"id": mid, "type": "chroma", "color": color, "intensity_value": float(intensity),
              "path": install_dir().joinpath("Resources", "Chroma2").as_posix(), "resource_id": "",
              "should_transfer_color": True, "version": "v2"})
    return m


def clear_chroma(d, seg):
    """取消色度抠图。"""
    m = get_ref(d, _seg(d, seg), "chromas", "chroma")
    if m is not None:
        _detach(d, _seg(d, seg), m)


# ---------------------------------------------------------------- 声音效果 / 换音色
def audio_effect_names():
    return resources("audio_effect")


def add_audio_effect(d, seg, name, params=None):
    """声音效果/换音色（可叠多个）。params: {参数名: 值}，如 扩音器 {"强弱": 1.0}、男生 {"音调": 0.375, "音色": 0.25}。
    不传 params 就用剪映面板的默认值（和界面里直接添加一样）；`jianying.py find --seg` 会列出当前参数。"""
    seg = _seg(d, seg)
    tpl = resource("audio_effect", name)
    m = {"id": new_id(), "constant_material_id": new_id(), "type": "audio_effect", "time_range": {},
         "source_platform": 1, "category_name": tpl.get("category_name") or ""}
    m.update(copy.deepcopy(tpl))
    if params:
        from .native import _effect_values
        _effect_values({'adjust_params':m.get('audio_adjust_params',[])},params)
    return _attach(d, seg, "audio_effects", m)


def clear_audio_effects(d, seg):
    """去掉该段全部声音效果/换音色。"""
    seg = _seg(d, seg)
    for cat, m in list(ref_materials(d, seg, "audio_effects")):
        _detach(d, seg, m)
