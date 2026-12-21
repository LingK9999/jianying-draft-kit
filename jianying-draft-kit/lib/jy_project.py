# -*- coding: utf-8 -*-
"""
剪映工程（目录级）操作：克隆工程、改工程名、登记素材。

- 草稿内容（Windows: draft_content.json；Mac 12.x: draft_info.json）的读写仍走 lib.draft_io.Draft；
  这里补的是 Draft 不管的旁路文件：draft_meta_info.json（加密）、Timelines/project.json、timeline_layout.json（明文）。
- 读取使用共享访问。克隆和写入需关闭草稿。
"""
import json
import os
import re
import time
import uuid
from pathlib import Path

from .draft_io import _get_crypto, _is_encrypted_bytes


from .draft_io import read_shared as read_bytes_shared, _stat


def write_bytes(path, data, *, expected=None):
    """临时文件 + 原子替换。"""
    from .draft_io import _atomic, _exclusive, _stat, Conflict
    p = Path(path).resolve()
    root = p.parent.parent if p.parent.name == 'Timelines' else p.parent
    stamp = _stat(p) if expected is None else expected
    def guard():
        if is_open(root) or _stat(p) != stamp:
            raise Conflict("工程被占用或已变化")
    with _exclusive(root):
        guard()
        if p.exists():
            from .draft_io import backup_folder
            old=read_bytes_shared(p)
            bak=backup_folder(root,None)/p.relative_to(root)
            bak.parent.mkdir(parents=True,exist_ok=True)
            bak.write_bytes(old)
            if bak.read_bytes()!=old:
                raise IOError('备份校验失败')
        _atomic(p, data, guard)
        if read_bytes_shared(p)!=data:
            raise Conflict('写入核对失败')


def load_json(path):
    """读 JSON（明/密文自适应）→ (obj, 是否密文)。"""
    raw = read_bytes_shared(path)
    if _is_encrypted_bytes(raw):
        return json.loads(_get_crypto().decrypt_bytes(raw).decode("utf-8")), True
    return json.loads(raw.decode("utf-8-sig")), False


def dump_json(obj, encrypted, compact=True):
    if encrypted:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
        return _get_crypto().encrypt_bytes(text.encode("utf-8"))
    return json.dumps(obj, ensure_ascii=False, indent=None if compact else 2).encode("utf-8")


def _swap_ids(text, mapping):
    for old, new in mapping.items():
        if old:
            text = re.sub(re.escape(old), lambda m: new.lower() if m.group(0).islower() else new.upper(), text, flags=re.I)
    return text


def clone_project(src, dst, name=None, new_ids=True):
    """把工程目录复制成一个新工程（源工程需关闭）。目标已存在则拒绝。
    new_ids=True：换 draft_id / 时间线 id / 工程内的 Timelines 文件夹名（推荐，首页列表不会认错）。
    不复制 .locked 和 .backup/。返回 (新目录, 新 draft_meta_info)。"""
    src, dst = Path(src).resolve(), Path(dst).resolve()
    if src in dst.parents or src==dst:
        raise ValueError("不能在源工程内复制工程")
    if is_open(src):
        raise ValueError("先关闭源工程，以免复制到不完整的时间线")
    if dst.exists():
        raise FileExistsError("目标已存在，拒绝覆盖: %s" % dst)
    from .draft_io import _stat
    watch=[src/'draft_meta_info.json',src/'draft_content.json',src/'draft_info.json',src/'Timelines'/'project.json']
    watch=[p for p in watch if p.is_file()]
    watch.extend((src/'Timelines').glob('*/draft_content.json'))
    stamps={p:_stat(p) for p in watch}
    meta, _ = load_json(src / "draft_meta_info.json")
    # The destination folder name is also the default visible name.
    mapping = {}
    if new_ids:
        mapping[str(meta["draft_id"])] = str(uuid.uuid4()).upper()
        pj = src / "Timelines" / "project.json"
        if pj.exists():
            proj, _ = load_json(pj)
            for t in proj.get("timelines", []):
                mapping[str(t["id"])] = str(uuid.uuid4()).upper()
            if proj.get("id"):
                mapping[str(proj["id"])] = str(uuid.uuid4()).upper()
        else:
            # 单时间线工程（Mac 12.x 的 draft_info.json、老版 draft_content.json）：内容里的 id 就是时间线 id，
            # timeline_layout.json 的 activeTimeline 也引用它，一并换成新的，首页不会和原件认混
            for fname in ("draft_content.json", "draft_info.json"):
                if (src / fname).is_file():
                    content, _ = load_json(src / fname)
                    if content.get("id"):
                        mapping[str(content["id"])] = str(uuid.uuid4()).upper()
                    break
    dst.mkdir(parents=True)
    now_us = int(time.time() * 1e6)
    for root, dirs, files in os.walk(str(src)):
        dirs[:] = [x for x in dirs if x not in (".backup",)]
        rel_root = Path(root).relative_to(src)
        parts = list(rel_root.parts)
        if len(parts) >= 2 and parts[0] == "Timelines":  # Timelines/<旧时间线id> → 新 id
            parts[1] = _swap_ids(parts[1], mapping)
        target_root = dst.joinpath(*parts)
        target_root.mkdir(parents=True, exist_ok=True)
        for fn in files:
            if fn in (".locked", ".jy-write.lock") or fn.endswith(".swap.tmp"):
                continue
            raw = read_bytes_shared(os.path.join(root, fn))
            low = fn.lower()
            if low == "draft_meta_info.json":
                enc = _is_encrypted_bytes(raw)
                meta = json.loads(_get_crypto().decrypt_bytes(raw).decode("utf-8") if enc else raw)
                meta["draft_fold_path"] = dst.as_posix()
                meta["draft_name"] = name or dst.name
                if new_ids:
                    meta["draft_id"] = mapping[str(meta["draft_id"])]
                meta["tm_draft_create"] = now_us
                meta["tm_draft_modified"] = now_us
                raw = dump_json(meta, enc)
            elif low.startswith("draft_content") or low in ("draft_info.json", "project.json", "project.json.bak", "timeline_layout.json", "template-2.tmp"):
                enc = _is_encrypted_bytes(raw)
                text = (_get_crypto().decrypt_bytes(raw) if enc else raw).decode("utf-8")
                text = _swap_ids(text, mapping)
                raw = _get_crypto().encrypt_bytes(text.encode("utf-8")) if enc else text.encode("utf-8")
            if is_open(dst):
                raise RuntimeError("克隆目标已被打开，停止写入半成品")
            with open(str(target_root / fn), "xb") as f:
                f.write(raw)
    if is_open(src) or any(_stat(p)!=stamp for p,stamp in stamps.items()):
        raise RuntimeError("克隆期间源工程发生变化，副本不可用: "+str(dst))
    return dst, meta


def is_open(project_dir):
    """工程是否正在剪映中打开（目录有 .locked）。打开着的工程不能外部写入。"""
    p=Path(project_dir)
    return os.path.lexists(p/'.locked') or any((p/'Timelines').glob('*/.locked'))


def lock_note(project_dir):
    """有 .locked 时的补充说明（没有返回空串）。剪映异常退出会留下残锁：文件时间很旧的，多半不是真的开着。
    只提示、不替用户删——删之前要确认剪映里确实没开着它。"""
    p = Path(project_dir) / ".locked"
    if not p.exists():
        return ""
    age = time.time() - p.stat().st_mtime
    if age > 86400:
        return "（.locked 是 %.0f 天前的，可能是上次异常退出留下的残锁——先确认剪映里没开着它，再请用户决定要不要删）" % (age / 86400)
    return ""


def rename_project(project_dir, name):
    """改首页显示的工程名（只改 draft_meta_info.draft_name，不动文件夹名——剪映自己也是这样）。
    注意：剪映在"返回首页"时会把工程文件夹改成和草稿同名（2026-12-06 实测）。"""
    p = Path(project_dir) / "draft_meta_info.json"
    stamp=_stat(p)
    obj, enc = load_json(p)
    obj["draft_name"] = name
    write_bytes(p, dump_json(obj, enc),expected=stamp)
    return obj


_MIXED_TYPES = ("video", "adjust", "filter", "effect", "text", "sticker")  # 开"素材混排"后会被改记成 mixed 的轨道类型


def set_project_flags(project_dir, draft, mixed=None, free_layers=None, float_render=None):
    """草稿设置里的三个工程级开关：mixed=素材混排、free_layers=自由层级、float_render=浮点链路。不传的项不动。
    剪映把它们同时写在 draft_content 和 Timelines/project.json 的 config 里，这里两边一起改（只改一边会被另一边带偏）。
    draft 传 lib.draft_io.Draft（改的是 .data，落盘由调用方 save）或纯 dict；工程必须没在剪映里打开。
    副作用：开/关素材混排会把相关轨道的 type 改成/改回 mixed 并补 flag=2；浮点链路会换调节类素材的资源包。
    （开关的结构来自 GUI 实测差分；外部直接开"素材混排"尚未做剪映往返验证，能不在外部开就别开。）"""
    if is_open(project_dir):
        raise ValueError('工程已打开')
    from . import jy_effects as E
    from . import jy_ops as O
    d = draft.data if hasattr(draft, "data") else draft
    if mixed is not None:
        on = bool(mixed)
        for t in d.get("tracks", []):
            if on:
                if t.get("type") in _MIXED_TYPES:
                    # 剪映实测：主视频轨不变，叠加视频轨本来就有 flag=2，调节/滤镜/文字轨补上 flag=2
                    is_video_track = t.get("type") == "video"
                    t["type"] = "mixed"
                    if "flag" not in t and not is_video_track:
                        t["flag"] = 2
            elif t.get("type") == "mixed":
                kind = O.track_kind(d, t)
                t["type"] = kind if kind not in ("mixed", "other") else "video"
                if t["type"] not in ("video",) and t.get("flag") == 2:
                    t.pop("flag", None)
        if on:
            d["mixed_track_mode_on"] = True
        else:
            d.pop("mixed_track_mode_on", None)
    if free_layers is not None:
        if free_layers:
            d["render_index_track_mode_on"] = True
        else:
            d.pop("render_index_track_mode_on", None)
    if float_render is not None:
        E.set_float_render(d, float_render)
    pj = Path(project_dir) / "Timelines" / "project.json"
    if pj.exists():
        stamp=_stat(pj)
        proj, enc = load_json(pj)
        cfg = proj.setdefault("config", {})
        cfg["mixed_track_mode_on"] = bool(d.get("mixed_track_mode_on"))
        cfg["render_index_track_mode_on"] = bool(d.get("render_index_track_mode_on"))
        cfg["use_float_render"] = E.uses_float_render(d)
        if hasattr(draft,'_pending_index'):
            if draft.index!=pj.resolve():
                raise ValueError("草稿路径与工程开关目标不一致")
            draft.check(True)
            draft._pending_index=dump_json(proj,enc)
        else:
            write_bytes(pj, dump_json(proj, enc),expected=stamp)
    return {"mixed_track_mode_on": bool(d.get("mixed_track_mode_on")),
            "render_index_track_mode_on": bool(d.get("render_index_track_mode_on")),
            "use_float_render": E.uses_float_render(d)}


def sync_meta_duration(project_dir, duration_us=None):
    """把 draft_meta_info.tm_duration 更新成当前全片时长（首页草稿卡片上显示的时长取自这里；
    剪映自己保存时才刷新，外部改完时长后卡片会显示旧值）。不给 duration_us 就从真源读。"""
    pdir = Path(project_dir)
    if duration_us is None:
        from .draft_io import Draft
        duration_us = int(Draft(str(pdir)).data.get("duration") or 0)
    p = pdir / "draft_meta_info.json"
    stamp=_stat(p)
    obj, enc = load_json(p)
    old = obj.get("tm_duration")
    obj["tm_duration"] = int(duration_us)
    write_bytes(p, dump_json(obj, enc),expected=stamp)
    return old


def register_media(project_dir, material, kind="video"):
    """把新媒体登记进 draft_meta_info.draft_materials（= 首页/编辑页"素材库"里的列表）。
    material 是 materials.videos[] 里的那条。"""
    p = Path(project_dir) / "draft_meta_info.json"
    stamp=_stat(p)
    meta, enc = load_json(p)
    entry = add_to_bin(meta, material, kind)
    write_bytes(p, dump_json(meta, enc),expected=stamp)
    return entry


def add_to_bin(meta, material, kind):
    groups = meta.setdefault("draft_materials", [])
    grp = next((g for g in groups if g.get("type") == 0), None)
    if grp is None:
        grp = {"type": 0, "value": []}
        groups.insert(0, grp)
    now = int(time.time())
    base = os.path.basename(str(material.get("path", "")).replace("\\", "/"))
    entry = {"ai_group_type": "", "create_time": now, "duration": int(material.get("duration", 0)), "enter_from": 0,
             "extra_info": base, "file_Path": str(material.get("path", "")).replace("\\", "/"),
             "height": int(material.get("height", 0)), "id": str(uuid.uuid4()).lower(), "import_time": now,
             "import_time_ms": int(time.time() * 1e3) * 1000, "item_source": 1, "material_color_tag": "", "md5": "",
             "metetype": kind, "roughcut_time_range": {"duration": int(material.get("duration", 0)), "start": 0},
             "sub_time_range": {"duration": -1, "start": -1}, "type": 0, "width": int(material.get("width", 0))}
    if material.get('local_material_id'):
        entry['id']=material['local_material_id']
    for it in grp.get('value', []):
        if it.get('id')==entry['id']:
            return it
    grp.setdefault('value', []).append(entry)
    return entry
