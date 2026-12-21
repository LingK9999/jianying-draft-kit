"""Compact, read-only views of a single saved timeline. One index per batch."""
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
import hashlib
import json
import ntpath

from . import jy_ops as ops
from .analysis import _text, _window
from .compound import _child
from .draft_io import Draft, Conflict, _stat


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def seconds_us(value):
    if type(value) not in (int, float, str):
        raise ValueError("请使用非负秒数")
    try:
        n = Decimal(str(value))
    except InvalidOperation as e:
        raise ValueError("不是有效的秒数") from e
    if not n.is_finite() or n < 0 or n > 10**11 or n*1000000 != int(n*1000000):
        raise ValueError("秒数最多保留六位小数")
    return int(n*1000000)


def shorten(text, limit):
    return text if len(text) <= limit else text[:limit-1] + "…"


def typography(material, styles, effects):
    """文字样式对应文本属性和有序样式段。文案、字符范围、动画和片段位置另查。"""
    attrs = {k: v for k, v in material.items() if
             k.startswith(("font_", "border_", "background_", "shadow_")) or
             k in ("bold_width", "italic_degree", "underline", "alignment", "letter_spacing",
                   "line_spacing", "typesetting", "text_color", "text_size", "has_shadow",
                   "global_alpha", "use_effect_default_color")}
    runs = [{k: v for k, v in run.items() if k != "range"} for run in styles]
    fx = [(m.get("type"), m.get("resource_id") or m.get("effect_id") or m.get("path") or m.get("id"),
           m.get("bloom_params")) for m in effects if m.get("type") in ("text_effect", "bloom")]
    if not (runs or attrs or fx):
        return None
    key = encode([attrs, (material.get("check_flag") or 0) & 120, runs, fx])
    return "ty-" + hashlib.sha256(key.encode()).hexdigest()[:16]


def run_brief(run):
    font = run.get("font") or {}
    solid = ((run.get("fill") or {}).get("content") or {}).get("solid") or {}
    info = {k: run[k] for k in ("range", "size", "bold", "italic") if k in run}
    if font:
        info["font"] = font.get("name") or ntpath.basename(font.get("path") or "") or font.get("id")
    color = solid.get("color")
    if isinstance(color, list) and len(color) >= 3 and all(type(c) in (float,int) and 0<=c<=1 for c in color[:3]):
        info["color"] = "#" + "".join(f"{round(v*255):02X}" for v in color[:3])
    if run.get("effectStyle"):
        info["effect"] = run["effectStyle"].get("id")
    for field in ("strokes", "shadows"):
        if run.get(field):
            info[field] = len(run[field])
    return info


class Index:
    """只在本次调用中存在。原生 ID 仅在本时间线和当前复合层级内使用。"""
    def __init__(self, data):
        self.data = data
        self.mat = ops.mat_index(data)
        self.tracks, self.rows = [], {}
        self.by = {key: defaultdict(list) for key in ("material", "style", "group", "kind", "track")}
        self.spans, self.styles, self.texts = {}, {}, {}
        self.related = defaultdict(list)
        self.missing = 0
        for ti, track in enumerate(data["tracks"]):
            state = [k for k, v in ops.track_state(data, track).items() if v]
            kinds = Counter()
            for s in track.get("segments", []):
                sid, mid = s["id"], s.get("material_id")
                if not sid or sid in self.rows:
                    raise ValueError("片段 ID 缺失或重复")
                cat, m = self.mat.get(mid, ("missing", {}))
                refs = list(dict.fromkeys(s.get("extra_material_refs") or []))
                self.missing += sum(ref not in self.mat for ref in [mid, *refs])
                kind = ops.segment_kind(data, s, index=self.mat)
                for ref in refs:
                    self.related[ref].append(sid)
                children = [self.mat[r][1] for r in refs if r in self.mat and self.mat[r][0] == "drafts"]
                if cat == "drafts":
                    children.append(m)
                nested = bool(children or m.get("draft_path") or m.get("category_name") == "compound")
                if nested:
                    kind = "compound"
                elif cat == "texts" and m.get("type") == "subtitle":
                    kind = "subtitle"
                kinds[kind] += 1
                span = _window(s, "target")
                if not span or span[1] < span[0]:
                    raise ValueError(f"片段缺少有效时间范围 {sid}")
                self.spans[sid] = span
                row = dict(id=sid, track=ti, kind=kind, span=[t / 1e6 for t in span])
                if nested:
                    child = children[0].get("draft") if len(children) == 1 else None
                    row["can_enter"] = cat != "missing" and isinstance(child, dict) and "tracks" in child
                if s.get("group_id"):
                    row["group"] = s["group_id"]
                if "hide" in state or s.get("visible") is False:
                    row["hidden"] = True
                if "mute" in state:
                    row["track_muted"] = True
                if cat == "texts":
                    if mid not in self.texts:
                        self.texts[mid] = _text(m)
                    content = self.texts[mid]
                    text = str(content.get("text") or "")
                    row["text"] = shorten(text, 64)
                    if len(text) > 64:
                        row["text_truncated"] = True
                    fx = [self.mat[r][1] for r in refs if r in self.mat and self.mat[r][0] == "effects"]
                    key = (mid, tuple(f.get("id") for f in fx))
                    if key not in self.styles:
                        self.styles[key] = typography(m, content.get("styles") or [], fx)
                    if self.styles[key]:
                        row["style"] = self.styles[key]
                elif kind != "compound":
                    name = ntpath.basename(m.get("material_name") or m.get("name") or m.get("path") or "")
                    if name:
                        row["name"] = shorten(name, 64)
                self.rows[sid] = (row, s)
                for key, lookup in self.by.items():
                    value = mid if key == "material" else row.get(key)
                    if value is not None:
                        lookup[value].append(sid)
            t = dict(track=ti, kinds=dict(kinds))
            if track.get("name"):
                t["name"] = shorten(track["name"], 48)
            if state:
                t["state"] = state
            self.tracks.append(t)
        self.conflicts = set()
        for g in (data.get("group_container") or {}).get("groups") or []:
            listed = set(g.get("group_members") or [])
            tagged = set(self.by["group"].get(g["id"], []))
            if listed != tagged:
                self.conflicts.add(g["id"])
                # Never infer group membership from a mismatched container.
                for sid in listed | tagged:
                    if sid in self.rows:
                        self.rows[sid][0]["group_conflict"] = True

    def overview(self):
        repeated = sorted(((k,len(v)) for k,v in self.by["style"].items() if len(v)>1),
                          key=lambda item: (-item[1], item[0]))
        return dict(view="overview", duration=self.data.get("duration", 0)/1e6,
                    canvas=ops.canvas_size(self.data), fps=ops.fps(self.data), tracks=self.tracks,
                    segments=len(self.rows), groups=len(self.by["group"]),
                    shared_materials=sum(len(v)>1 for v in self.by["material"].values()),
                    repeated_styles=len(repeated), top_styles=[dict(style=k, uses=n) for k,n in repeated[:5]],
                    missing_refs=self.missing, group_conflicts=len(self.conflicts))

    def focus(self, sid):
        if sid not in self.rows:
            sid = ops._seg(self.data, sid)["id"]
        row, seg = self.rows[sid]
        mid = seg.get("material_id")
        item = dict(row, material=mid, uses=len(self.by["material"].get(mid, [])),
                    target_us=self.spans[sid], source_us=_window(seg, "source"))
        if row.get("group"):
            item["group_size"] = len(self.by["group"][row["group"]])
            item.setdefault("group_conflict", False)
        if row.get("style"):
            item["style_uses"] = len(self.by["style"][row["style"]])
        if mid in self.texts:
            content = self.texts[mid]
            runs = content.get("styles") or []
            text = str(content.get("text") or "")
            item["text"] = shorten(text, 256)
            item["text_truncated"] = len(text) > 256
            item["run_count"] = len(runs)
            item["runs"] = [run_brief(v) for v in runs[:8]]
        clip = seg.get("clip") or {}
        if clip:
            item["base_transform"] = {k: clip[k] for k in ("transform","scale","rotation","alpha") if k in clip}
        kfs = seg.get("common_keyframes") or []
        if kfs:
            item["animated"] = sorted(set(k["property_type"] for k in kfs if k.get("property_type")))[:16]
        refs = list(dict.fromkeys(seg.get("extra_material_refs") or []))
        item["ref_count"] = len(refs)
        if refs:
            item["refs"] = []
            for ref in refs[:12]:
                cat, m = self.mat.get(ref, ("missing", {}))
                part = dict(kind=cat, id=ref)
                if m.get("name"):
                    part["name"] = shorten(m["name"], 60)
                item["refs"].append(part)
        return dict(view="focus", item=item)

    def query(self, q):
        if not isinstance(q, dict):
            raise ValueError("每个查询须为 JSON 对象")
        if not q:
            return self.overview()
        if "seg" in q:
            if len(q) != 1 or not isinstance(q["seg"], str) or not q["seg"]:
                raise ValueError("seg 只能单独使用，请传入有效的片段 ID")
            return self.focus(q["seg"])
        unknown = set(q) - set(self.by) - {"start","end","at","offset","limit"}
        if unknown:
            raise ValueError(f"未知筛选字段 {sorted(unknown)}")
        offset, limit = q.get("offset", 0), q.get("limit", 20)
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("offset 为非负整数，limit 为 1–50 的整数")
        if "at" in q:
            if "start" in q or "end" in q:
                raise ValueError("at 与 start/end 不能同时传入")
            a = seconds_us(q["at"])
            b = a + 1
        else:
            a = seconds_us(q.get("start", 0))
            b = seconds_us(q["end"]) if "end" in q else None
            if b is not None and a >= b:
                raise ValueError("需要 start < end")
        filters = []
        for key, lookup in self.by.items():
            if key not in q:
                continue
            value = q[key]
            if key == "track":
                if type(value) is not int or value < 0:
                    raise ValueError("轨道编号从 0 开始")
            elif not isinstance(value, str) or not value:
                raise ValueError(f"{key} 应为非空字符串")
            if key == "kind" and value == "text":
                # Match inspect's broad text filter while preserving the specific row kind.
                filters.append(lookup.get("text", []) + lookup.get("subtitle", []))
            elif key == "material":
                if value not in self.mat:
                    matches = [v for v in self.mat if len(value) >= 6 and v.startswith(value)]
                    if len(matches) != 1:
                        raise ValueError("素材 ID 不存在或不唯一")
                    value = matches[0]
                filters.append(set(lookup.get(value, ())).union(self.related.get(value, ())))
            else:
                filters.append(lookup.get(value, []))
        filters.sort(key=len)
        ids = filters[0] if filters else self.rows
        if len(filters) > 1:
            ids = set(ids).intersection(*filters[1:])
        hits = [i for i in ids if self.spans[i][1] > a and (b is None or self.spans[i][0] < b)]
        hits.sort(key=lambda i: (self.spans[i][0], self.rows[i][0]["track"], i))
        return dict(view="clips", total=len(hits), offset=offset,
                    items=[self.rows[i][0] for i in hits[offset:offset+limit]])


def translate_project(project, queries=None, *, timeline=None, inside=(), revision=None):
    """时间以秒输入。只读取磁盘快照，一批查询共用一个索引。"""
    if queries is None:
        queries = [{}]
    if not isinstance(queries, list) or not 1 <= len(queries) <= 16:
        raise ValueError("一批传 1–16 个查询")
    draft = Draft(project, timeline)
    version = draft.revision
    if revision is not None and version != revision:
        raise Conflict("工程已更新，请重新查询")
    data, parents = draft.data, []
    for sid in ([inside] if isinstance(inside, str) else inside):
        if not isinstance(sid, str):
            raise ValueError("inside 需要复合片段 ID")
        seg = ops._seg(data, sid)
        parents.append(seg["id"])
        _, data = _child(data, seg)
    idx = Index(data)
    views = [idx.query(q) for q in queries]
    if any(_stat(p) != stamp for p, stamp in draft._stamps.items()):
        raise Conflict("读取中工程已变化，请重新查询")
    return dict(schema="jy.view/1", timeline=draft.timeline,
                timelines=[{k:r.get(k) for k in ("id","name","update_time")} for r in draft.timelines],
                inside=parents, revision=version, open=draft.is_open(), unit="s", views=views)
