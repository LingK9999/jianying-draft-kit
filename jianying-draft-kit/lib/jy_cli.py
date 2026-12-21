"""剪映草稿 CLI。inspect、ops、api --json 共用 Python 接口。"""
import argparse
import inspect
import json
import sys
from pathlib import Path

from . import jy_effects as E, jy_ops as O, jy_project as P
from .draft_io import Draft, resolve_draft_file
from . import native as N, assets as A, layout as L, captions as C, compound as G
from .batch import execute, inspect_project

US = 1000000
_EXCLUDE = {"new_id", "us", "probe_media", "rebase_path", "path_exists", "templates", "install_dir", "user_data_dir",
            "resolve_resource_path", "dump_json", "load_json", "read_bytes_shared", "write_bytes", "mat_index"}


def registry():
    """可被 ops 调用的函数 {名: 函数}：lib.jy_ops / lib.jy_effects 里第一个参数是 d 的公开函数。"""
    out = {}
    for mod in (O, E, N, A, L, C, G):
        for name, fn in vars(mod).items():
            if (callable(fn) and not name.startswith("_") and name not in _EXCLUDE
                    and getattr(fn, "__module__", "") == mod.__name__ and not isinstance(fn, type)):
                params = list(inspect.signature(fn).parameters)
                if params and params[0] == "d":
                    out[name] = fn
    return out


def _project_dir(project):
    """工程根目录（真源在 …/Timelines/<id>/draft_content.json 时往上三级，老工程在根目录时往上一级）。"""
    src, _ = resolve_draft_file(project)
    p = Path(src)
    return p.parent.parent.parent if p.parent.parent.name == "Timelines" else p.parent


def _resolve(v, named):
    if isinstance(v, str) and v.startswith("$") and v[1:] in named:
        return named[v[1:]]
    if isinstance(v, list):
        return [_resolve(x, named) for x in v]
    if isinstance(v, dict):
        return {k: _resolve(x, named) for k, x in v.items()}
    return v


_META = ("fn", "seg", "args", "kw", "as", "comment", "note")  # 这些键不是函数参数


def _short(v, d=None):
    if isinstance(v, dict):
        if "target_timerange" in v:
            s = "段 %s" % str(v.get("id", ""))[:8]
            tail = O.empty_tail(d, v) if d is not None else 0
            if tail:
                s += "  ⚠ 时间线时长超过取材 %.2fs，这一截没有内容" % (tail / float(US))
            return s
        if "time_range" in v and "title" in v:  # 标记项：存的是片段的源时间
            return "标记「%s」 源时间 %.3fs" % (v.get("title"), (v["time_range"] or {}).get("start", 0) / float(US))
        if "keyframe_list" in v and "property_type" in v:  # 关键帧组：time_offset 是片段的源时间
            return "关键帧 %s（%d 个点，存的是源时间 %s）" % (
                v.get("property_type"), len(v["keyframe_list"]),
                " / ".join("%.3fs" % (q.get("time_offset", 0) / float(US)) for q in v["keyframe_list"][:6])
                + (" …" if len(v["keyframe_list"]) > 6 else ""))
        if v.get("name") or v.get("type"):
            return str(v.get("name") or v.get("type"))
        return json.dumps(v, ensure_ascii=False, default=str)[:80]
    if isinstance(v, (list, tuple)):
        return "[%s]" % ", ".join(str(_short(x, d)) for x in v)
    return str(v)


def run_ops(d, ops, out=sys.stdout):
    """在 dict 上顺序执行操作；任何一步出错就抛出（此时还没有落盘）。返回 {(序号): 返回值}。"""
    reg = registry()
    named, results = {}, {}
    for i, op in enumerate(ops):
        if not isinstance(op, dict) or "fn" not in op:
            raise ValueError("第 %d 项不是 {'fn': ...} 结构: %r" % (i, op))
        fn = op["fn"]
        if fn not in reg:
            raise ValueError("第 %d 项：未知函数 %r（可用：jianying.py api）" % (i, fn))
        kw = {k: _resolve(v, named) for k, v in op.items() if k not in _META and not k.startswith("_")}
        kw.update({k: _resolve(v, named) for k, v in (op.get("kw") or {}).items()})
        args = [_resolve(v, named) for v in (op.get("args") or [])]
        if "seg" in op:
            args.insert(0,_resolve(op["seg"],named))
        try:
            bound=inspect.signature(reg[fn]).bind(d,*args,**kw).arguments
            key=bound.get('seg',bound.get('clip'))
            if key is not None:
                if not isinstance(key,str):
                    raise ValueError('seg/clip 需要片段 ID')
                tr,_=O.find_segment(d,key)
                if fn.startswith(('set_', 'add_', 'clear_', 'remove_', 'trim_', 'split_', 'delete_', 'replace_', 'move_', 'separate_')):
                    N._unlocked(tr)
            if 'track' in bound and isinstance(bound['track'],dict):
                raise ValueError('轨道请用 ID 或序号')
            ret = reg[fn](d, *args, **kw)
        except Exception as e:  # noqa: BLE001 - 原样带出第几项，方便定位
            raise RuntimeError("第 %d 项 %s 失败: %s: %s" % (i, fn, type(e).__name__, e)) from e
        names = op.get("as") or []
        names = [names] if isinstance(names, str) else list(names)
        rets = list(ret) if names and isinstance(ret, (tuple, list)) else [ret]
        if len(names) > len(rets) or (names and not all(isinstance(x, dict) and "id" in x for x in rets[:len(names)])):
            raise RuntimeError("第 %d 项 %s 的返回值不是片段，不能用 as 记名" % (i, fn))
        for name, x in zip(names, rets):  # split_segment 这类返回多段的，用 "as": ["前半名", "后半名"]
            if name in named:
                raise ValueError("重复操作别名 "+name)
            named[name] = str(x["id"])
        results[i] = ret
        if out is None:
            continue
        note = ""
        try:  # 草稿里关键帧/标记存的是片段的源时间（曲线变速段和时间线时间差很多），换成时间线时刻给人看
            if fn == "add_marker" and isinstance(ret, dict) and "time_range" in ret:
                host = O._seg(d, args[0]) if (args and args[0] is not None) else O.segment_at(d, kw.get("time_us", 0))
                note = "  ← 时间线上在 %.3fs" % (O.to_timeline_time(d, host, (ret["time_range"] or {}).get("start", 0)) / float(US))
            elif fn == "set_keyframes" and isinstance(ret, dict) and "keyframe_list" in ret and args and args[0] is not None:
                host = O._seg(d, args[0])
                note = "  ← 时间线上在 %s" % " / ".join(
                    "%.3fs" % (O.to_timeline_time(d, host, q.get("time_offset", 0)) / float(US)) for q in ret["keyframe_list"][:6])
        except Exception:  # noqa: BLE001 - 只是提示，换算不了就不显示
            note = ""
        print("  %2d %-22s → %s%s" % (i, fn, _short(ret, d), note), file=out)
    return results


def _emit(data):
    print(json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(",",":")))


_VIEW_FIELDS = ("at", "start", "end", "seg", "style", "material", "group", "kind", "track", "offset", "limit")


def cmd_view(a):
    from .translate import translate_project
    single = {k:getattr(a,k) for k in _VIEW_FIELDS if getattr(a,k) is not None}
    if a.batch is not None:
        if single:
            raise ValueError("--batch 和单条筛选条件不能同时使用")
        raw = sys.stdin.read().lstrip("\ufeff") if a.batch == "-" else Path(a.batch).read_text(encoding="utf-8-sig")
        queries = json.loads(raw)
        if not isinstance(queries, list):
            raise ValueError("--batch 需要 JSON 查询数组")
    else:
        queries = [single]
    _emit(translate_project(a.project, queries, timeline=a.timeline, inside=a.inside, revision=a.if_revision))


def cmd_inspect(a):
    _emit(inspect_project(a.project,timeline=a.timeline,detail=a.detail,summary=a.summary,
                          at=a.at,start=a.start,end=a.end,material=a.material,
                          filename=a.filename,seg=a.seg,track=a.track,kind=a.kind,check_files=a.check_files,inside=a.inside))


def cmd_preview(a):
    from .preview import preview_project
    ops=None
    if a.ops:
        raw=sys.stdin.read() if a.ops=='-' else Path(a.ops).read_text(encoding='utf-8-sig')
        ops=json.loads(raw)
        if ops is None:
            raise ValueError('预演批次不能为空')
    _emit(preview_project(a.project,[O.us(t) for t in a.at],output=a.output,timeline=a.timeline,
           max_edge=a.max_edge,ops=ops,timeout=a.timeout,expected_revision=a.if_revision))


def cmd_frame(a):
    from .source_frame import source_frame
    _emit(source_frame(a.project,a.seg,O.us(a.at),a.output,timeline=a.timeline))


def cmd_resources(a):
    if a.kind in A.KINDS:
        items=A.cached(a.kind,a.query)
        info=dict(kind=a.kind,names=[r['name'] for r in items],count=len(items))
        if a.details:
            info['items']=items
        _emit(info)
        return
    if a.kind=='animation':
        names=E.animation_names(a.type or 'in',a.panel if a.panel is not None else 'video')
    elif a.kind=='lut':
        names=E.lut_names()
    else:
        names=E.resources(a.kind,{'apply_target_type':2} if a.kind=='video_effect' else None)
    if a.query:
        names=[n for n in names if a.query.casefold() in n.casefold()]
    _emit(dict(kind=a.kind,names=names))


def cmd_info(a):
    if a.json:
        dr=Draft(a.project)
        _emit(dict(project=str(dr.root),open=dr.is_open(),canvas=O.canvas_size(dr.data),
                   fps=O.fps(dr.data),duration=dr.duration,timeline=dr.timeline))
        return
    d = Draft(a.project).data
    pdir = _project_dir(a.project)
    w, h = O.canvas_size(d)
    print("工程: %s%s" % (pdir.name, ("  [剪映里打开着，不能外部写]%s" % P.lock_note(pdir)) if P.is_open(pdir) else ""))
    print("目录: %s" % pdir)
    print("协议: %s   画布: %dx%d%s   帧率: %s   时长: %.2fs" % (
        d.get("new_version"), w, h, (" (" + d["canvas_config"]["ratio"] + ")") if (d.get("canvas_config") or {}).get("ratio") else "",
        O.fps(d), (d.get("duration") or 0) / float(US)))
    flags = [n for n, on in (("素材混排", d.get("mixed_track_mode_on")), ("自由层级", d.get("render_index_track_mode_on")),
                             ("浮点链路", E.uses_float_render(d))) if on]
    print("工程开关: %s" % ("、".join(flags) or "都关着"))
    for i, t in enumerate(d.get("tracks", [])):
        st = O.track_state(d, t)
        marks = "".join(k for k, v in (("静", st["mute"]), ("隐", st["hide"]), ("锁", st["lock"])) if v)
        print("  轨%-2d %-7s %-6s %d 段" % (i, t.get("type"), O.track_kind(d, t) + ("/" + marks if marks else ""), len(t.get("segments", []))))
    print("片段: python jianying.py find <工程>")
    print("\n本机可用资源（没有的让用户在剪映里给任意片段加一次即下载）:")
    for label, names in (("入场动画", E.animation_names("in")), ("出场动画", E.animation_names("out")),
                         ("循环动画", E.animation_names("loop")), ("转场", E.resources("transition")),
                         ("滤镜", E.filter_names()), ("蒙版", E.mask_names()), ("画面特效", E.resources("video_effect")),
                         ("声音效果", E.audio_effect_names()), ("LUT", E.lut_names()), ("混合模式", list(E.mix_modes())),
                         ("曲线变速预设", list(O.CURVE_PRESETS)), ("调节项", list(E.ADJUST_TYPES)),
                         ("HSL 色", list(E.HSL_COLORS.values())), ("标记色", list(O.MARK_COLORS))):
        print("  %-8s %s" % (label, "、".join(names) or "（无）"))


_ANIM_LABEL = {"in": "入场", "out": "出场", "loop": "循环", "combo": "组合", "group": "组合"}


def _kf_value(d, ptype, values):
    """关键帧的值换回入库口径（位置=像素、缩放=倍、旋转=度、透明度=0~1），和 set_keyframes 收的一致。"""
    if not values:
        return "-"
    w, h = O.canvas_size(d)
    v = values[0]
    if ptype == "KFTypePositionX":
        return "%.1fpx" % (v * w / 2.0)
    if ptype == "KFTypePositionY":
        return "%.1fpx" % (v * h / 2.0)
    if ptype in ("KFTypeScaleX", "KFTypeScaleY"):
        return "%.3f倍" % v
    if ptype == "KFTypeRotation":
        return "%.2f°" % v
    if ptype == "KFTypeAlpha":
        return "%.2f" % v
    return json.dumps(values)


def _seg_details(d, seg):
    """find --seg 的细节：关键帧点列、蒙版数值、动画/转场/声音效果的参数——不光看出"有"，还要看出"对不对"。"""
    kfs = seg.get("common_keyframes") or []
    if kfs:
        print("  关键帧点列（时间线时刻 → 值；set_keyframes 默认也按这个口径收）:")
        for k in kfs:
            pts = ["%.3fs→%s" % (O.to_timeline_time(d, seg, q.get("time_offset", 0)) / float(US), _kf_value(d, k.get("property_type"), q.get("values")))
                   for q in k.get("keyframe_list", [])]
            print("    %-18s %s" % (k.get("property_type"), "  ".join(pts)))
    w, h = O.canvas_size(d)
    for _, m in O.ref_materials(d, seg, "common_mask"):
        c = m.get("config") or {}
        parts = []
        if c.get("width") is not None:
            parts.append("宽 %.0fpx" % (c["width"] * w))
        if c.get("height") is not None:
            parts.append("高 %.0fpx" % (c["height"] * h))
        if c.get("centerX") is not None:
            parts.append("中心X %.0fpx" % (c["centerX"] * w / 2.0))
        if c.get("centerY") is not None:
            parts.append("中心Y %.0fpx" % (c["centerY"] * h / 2.0))
        if c.get("rotation") is not None:
            parts.append("旋转 %.1f°" % c["rotation"])
        if c.get("feather") is not None:
            parts.append("羽化 %d（面板值）" % round(c["feather"] * 100))
        warn = "  ⚠ 宽或高为 0，整段不可见" if (m.get("name") != "线性" and not (c.get("width") and c.get("height"))) else ""
        print("  蒙版: %s  %s%s" % (m.get("name"), "  ".join(parts) or "（没有数值参数）", warn))
    for _, m in O.ref_materials(d, seg, "material_animations"):
        an = [a for a in m.get("animations") or [] if a.get("name")]
        if an:
            print("  动画: %s" % "  ".join("%s %s %.2fs" % (_ANIM_LABEL.get(a.get("type"), a.get("type")), a.get("name"),
                                                     (a.get("duration") or 0) / float(US)) for a in an))
    for _, t in O.ref_materials(d, seg, "transitions"):
        print("  转场（加在本段尾部）: %s %.2fs" % (t.get("name"), (t.get("duration") or 0) / float(US)))
    for _, e in O.ref_materials(d, seg, "audio_effects"):
        ps = " ".join("%s=%g" % (p.get("name"), p.get("value")) for p in e.get("audio_adjust_params") or [])
        print("  声音效果: %s%s" % (e.get("name"), ("（%s）" % ps) if ps else "（用剪映默认参数）"))


def cmd_find(a):
    d = Draft(a.project).data
    if a.seg:
        seg = O._seg(d, a.seg)
        track, _ = O.find_segment(d, seg)
        tr = seg.get("target_timerange") or {}
        print("段 %s  轨序号 %d（%s）  素材: %s" % (seg["id"][:8], d["tracks"].index(track), track.get("type"),
                                                 (O.mat_index(d).get(seg.get("material_id")) or ("", {}))[1].get("material_name")
                                                 or (O.mat_index(d).get(seg.get("material_id")) or ("", {}))[1].get("name")))
        sp = O.get_ref(d, seg, "speeds", "speed") or {}
        curve = (sp.get("curve_speed") or {})
        print("  时间线 %.3fs ~ %.3fs   源: %s   倍速: %s%s" % (
            tr.get("start", 0) / float(US), (tr.get("start", 0) + tr.get("duration", 0)) / float(US), seg.get("source_timerange"),
            O.get_speed(d, seg), ("（曲线变速%s——关键帧/标记照样按时间线时间给，库按曲线反算）"
                                  % (" " + curve["name"] if curve.get("name") else "")) if sp.get("mode") else ""))
        tail = O.empty_tail(d, seg)
        if tail:
            print("  ⚠ 时间线时长比取材多 %.2fs：这一截没有内容（无声/定格）" % (tail / float(US)))
        print("  位置(px): %s  缩放: %s%s  旋转: %s  不透明度: %s  镜像: %s" % (
            tuple(round(v, 1) for v in O.get_position(d, seg)), (seg.get("clip") or {}).get("scale"),
            "" if seg.get("uniform_scale", {}) == {} else "(非等比)", (seg.get("clip") or {}).get("rotation", 0.0),
            (seg.get("clip") or {}).get("alpha", 1.0), (seg.get("clip") or {}).get("flip")))
        print("  体积: %.1f dB  可见: %s  关键帧属性: %s" % (
            O.get_volume_db(seg), seg.get("visible", True), [k["property_type"] for k in seg.get("common_keyframes") or []]))
        cats = {}
        for cat, m in O.ref_materials(d, seg):
            cats.setdefault(cat, []).append(m.get("name") or m.get("type") or "")
        print("  伴生效果: %s" % json.dumps(cats, ensure_ascii=False))
        _seg_details(d, seg)
        return
    if a.at is not None:
        seg = O.segment_at(d, int(round(a.at * US)))
        print("时刻 %.3fs 上的片段: %s" % (a.at, seg["id"][:8] if seg else "无"))
        return
    idx=O.mat_index(d)
    for i, t in enumerate(d.get("tracks", [])):
        for s in t.get("segments", []):
            typ=O.segment_kind(d,s,index=idx)
            if a.kind and typ != a.kind:
                continue
            tr = s.get("target_timerange") or {}
            vm = (idx.get(s.get("material_id")) or ("", {}))[1]
            print("%s  轨%-2d %-7s %7.3f ~ %-7.3f  %s%s%s" % (
                s["id"][:8], i, typ, tr.get("start", 0) / float(US),
                (tr.get("start", 0) + tr.get("duration", 0)) / float(US),
                vm.get("material_name") or vm.get("name") or vm.get("type") or "", "  [停用]" if s.get("visible") is False else "",
                "  ⚠后段无内容" if O.empty_tail(d, s,index=idx) else ""))
    for t, title, color, s in O.list_markers(d,index=idx):
        print("标记  %7.3fs  %s  (%s, 段 %s)" % (t / float(US), title, color, s["id"][:8]))


def cmd_ops(a):
    raw=sys.stdin.read() if a.ops=='-' else Path(a.ops).read_text(encoding='utf-8-sig')
    report=execute(a.project,json.loads(raw),dry_run=a.dry_run,timeline=a.timeline,
                   backup_dir=a.backup_dir,sync_meta=not a.no_sync_meta,expected_revision=a.if_revision)
    _emit(report)

PJ_FUNCS = ("clone_project", "rename_project", "set_project_flags", "register_media", "sync_meta_duration", "is_open",
            "lock_note")


def cmd_api(a):
    """不带过滤：函数索引（签名 + 第一句）。带过滤：按函数名和说明文字模糊匹配，打印完整说明。
    第二轮干跑的教训：原来只按函数名精确匹配、只打印说明的第一行，`api keyframes` 什么都查不到。"""
    want = [w.lower() for w in (a.filter or [])]

    def hit(text):
        return any(w in text.lower() for w in want)

    rows = [(name, fn) for name, fn in sorted(registry().items())
            if not want or hit(name + "\n" + (inspect.getdoc(fn) or ""))]
    if a.json:
        _emit([dict(fn=n,signature=str(inspect.signature(f)),doc=inspect.getdoc(f)) for n,f in rows])
        return
    if not want:
        for name, fn in rows:
            doc = (inspect.getdoc(fn) or "").replace("\n", " ")
            print("%-52s %s" % (name + str(inspect.signature(fn)), doc.split("。")[0][:90]))
        print("\n看某个函数的完整说明：api <函数名或关键字>（如 api mask、api keyframes）")
    else:
        if not rows:
            print("没有匹配 %r 的函数。全部函数名：\n  %s" % (" ".join(a.filter), "、".join(sorted(registry()))))
        for name, fn in rows:
            print("%s%s\n    %s\n" % (name, inspect.signature(fn), (inspect.getdoc(fn) or "（无说明）").replace("\n", "\n    ")))
    pj = [n for n in PJ_FUNCS if not want or hit(n + "\n" + (inspect.getdoc(getattr(P, n)) or ""))]
    if pj:
        print("%sjy_project（第一个参数是工程目录，不在 ops 里）:" % ("" if not want else "\n"))
        for name in pj:
            if want:
                print("%s%s\n    %s\n" % (name, inspect.signature(getattr(P, name)),
                                         (inspect.getdoc(getattr(P, name)) or "").replace("\n", "\n    ")))
            else:
                print("%s%s" % (name, inspect.signature(getattr(P, name))))


def cmd_clone(a):
    """把工程复制成新工程（新 draft_id / 时间线 id）。dst 给完整目录路径。"""
    out, meta = P.clone_project(a.src, Path(a.dst), name=a.name)
    print("已克隆 → %s  草稿名: %s" % (out, meta.get("draft_name")))
    return 0


def main(argv=None):
    for stream in (sys.stdout,sys.stderr,sys.stdin):
        if hasattr(stream,'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    ap = argparse.ArgumentParser(prog="python jianying.py", description="剪映工程查询 / 批量修改")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("view", help="按需读工程概览、片段列表或单个对象详情，支持一批多查")
    p.add_argument("project")
    p.add_argument("--timeline")
    p.add_argument("--inside", action="append", default=[], help="进入复合片段，可从外到内重复指定")
    p.add_argument("--if-revision", help="仅查询指定的已保存版本")
    p.add_argument("--batch", help="UTF-8 JSON 查询数组文件，- 从标准输入读。时间以秒计")
    for k in _VIEW_FIELDS:
        p.add_argument("--"+k, type=int if k in ("track","limit","offset") else str)
    p.set_defaults(fn=cmd_view)
    p = sub.add_parser("inspect",help="结构化查询工程及素材引用，时间筛选单位秒")
    p.add_argument("project")
    for k in ("timeline","seg","material","filename","kind","track"):
        p.add_argument("--"+k)
    for k in ("at","start","end"):
        p.add_argument("--"+k,type=lambda s:O.us(float(s)))
    mode=p.add_mutually_exclusive_group()
    mode.add_argument("--summary",action="store_true")
    mode.add_argument("--detail",action="store_true")
    p.add_argument("--check-files",action="store_true",help="按筛选范围检查本地媒体是否可用")
    p.add_argument("--inside",action="append",help="进入内嵌复合片段，可重复，时码相对于当前子时间线")
    p.set_defaults(fn=cmd_inspect)
    p=sub.add_parser("resources",help="按类型查询当前已缓存的资源")
    p.add_argument("kind",choices=['animation','filter','effect_mask','video_effect','mask','transition','audio_effect','lut','mix_mode',*A.KINDS])
    p.add_argument('--query',default='')
    p.add_argument('--details',action='store_true')
    p.add_argument("--panel")
    p.add_argument("--type")
    p.set_defaults(fn=cmd_resources)
    p=sub.add_parser("preview",help="后台渲染剪映原生合成帧，可批量、可先预演修改，不打开工程或写入草稿")
    p.add_argument('project')
    p.add_argument('--at',type=float,nargs='+',required=True,help='时间线秒数，可指定多个')
    p.add_argument('--timeline')
    p.add_argument('--ops',help='可选预演批次路径或 -，不写回草稿')
    p.add_argument('--if-revision')
    p.add_argument('--output',help='新目录，单帧也可指定新 PNG。默认系统临时目录')
    p.add_argument('--max-edge',type=int,default=1280)
    p.add_argument('--timeout',type=float,default=60)
    p.set_defaults(fn=cmd_preview)
    p=sub.add_parser("frame",help="由时间线定位原视频帧，不含剪映合成效果")
    p.add_argument('project')
    p.add_argument('--at',type=float,required=True)
    p.add_argument('--seg',required=True)
    p.add_argument('--timeline')
    p.add_argument('--output',required=True)
    p.set_defaults(fn=cmd_frame)
    p = sub.add_parser("info", help="工程概况 + 本机可用资源")
    p.add_argument("project")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_info)
    p = sub.add_parser("find", help="列片段 / 查时刻 / 看片段详情")
    p.add_argument("project")
    p.add_argument("--kind")
    p.add_argument("--at", type=float)
    p.add_argument("--seg")
    p.set_defaults(fn=cmd_find)
    p = sub.add_parser("ops", help="按 JSON 批量改工程")
    p.add_argument("project")
    p.add_argument("--ops", required=True)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--backup-dir")
    p.add_argument("--if-revision",help="只在工程仍与检查结果一致时写入")
    p.add_argument("--timeline")
    p.add_argument("--no-sync-meta", action="store_true")
    p.set_defaults(fn=cmd_ops)
    p = sub.add_parser("api", help="函数表")
    p.add_argument("filter", nargs="*")
    p.add_argument("--json",action="store_true")
    p.set_defaults(fn=cmd_api)
    p = sub.add_parser("clone", help="复制成新工程")
    p.add_argument("src")
    p.add_argument("dst")
    p.add_argument("--name")
    p.set_defaults(fn=cmd_clone)
    a = ap.parse_args(argv)
    try:
        return a.fn(a) or 0
    except Exception as exc:
        print(json.dumps(dict(error=type(exc).__name__,message=str(exc)),ensure_ascii=False),file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
