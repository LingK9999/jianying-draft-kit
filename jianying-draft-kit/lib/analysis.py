"""Indexed view of the saved timeline. No resource scans or media decoding."""
from collections import defaultdict
import json
import ntpath
import os
from . import jy_ops as O

def _window(s, key):
    r = s.get(key + '_timerange')
    if not r:
        return None
    start = r.get('start', 0)
    return [start, start + r.get('duration', 0)]

def _brief(m):
    fields = ('type','name','material_name','path','duration','resource_id','value',
              'width','height','local_material_id','category_name','video_id','apply_target_type',
              'speed','color','blur','crop','sticker_id','fade_in_duration','fade_out_duration','config','time_range')
    obj={k:m[k] for k in fields if m.get(k) is not None and m[k]!=''}
    for key in ('animations','adjust_params','audio_adjust_params','effect_mask','mark_items'):
        if m.get(key):
            obj[key]=[{k:v for k,v in item.items() if k in
                       ('name','type','value','start','duration','config','constant_material_id','time_range','title')}
                      for item in m[key] if isinstance(item,dict)]
    return obj

def _text(m):
    raw = m.get('content') or ''
    try:
        value = json.loads(raw) if isinstance(raw,str) else raw
    except ValueError:
        return {'text':raw}
    return value if isinstance(value,dict) else {'text':raw}

def _file_status(raw,project_root,rid=''):
    from pathlib import Path
    import re
    if not raw or '://' in raw:
        return 'unresolved'
    p=Path(raw)
    try:
        if re.match(r'^[A-Za-z]:[\\/]',raw) or raw.startswith('/Users/') or raw.startswith('@JY_'):
            # 另一台机器（或旧版本目录）上的路径：换算到本机再判断，找不到算 unresolved 而不是 missing
            from . import jy_effects as E
            new,ok=E.resolve_path_for_machine(raw,rid)
            if ok:
                return 'available' if os.path.isfile(new) else 'not_file'
            return 'unresolved'
        if raw.startswith('##'):
            # Resolve only project-relative media, never walk sibling folders.
            hit=re.fullmatch(r'##_draftpath_placeholder_[A-Za-z0-9_-]+_##[/\\](.+)',raw)
            if not hit or project_root is None:
                return 'unresolved'
            p=(Path(project_root)/hit[1]).resolve()
            if not p.is_relative_to(Path(project_root).resolve()):
                return 'unresolved'
        if not p.is_absolute():
            return 'unresolved'
        p.stat()
        return 'available' if p.is_file() else 'not_file'
    except FileNotFoundError:
        return 'missing'
    except (OSError,ValueError,RuntimeError):
        return 'inaccessible'

def analyze(d, *, detail=False, at=None, start=None, end=None, material=None,
            seg=None, track=None, kind=None, summary=False, filename=None, check_files=False, project_root=None):
    """Inspect one draft dict. Time filters are microseconds, end exclusive."""
    idx=O.mat_index(d)
    usage,related,files = defaultdict(list), defaultdict(list), defaultdict(list)
    names,missing,groups = {}, [], defaultdict(list)
    rows,tracks=[],[]
    unresolved=[]
    disk={}
    if start is not None and end is not None and start>=end:
        raise ValueError("时间窗口应满足 start < end")
    chosen = O._seg(d,seg) if seg is not None else None
    if track is not None:
        track=O._track(d,track)
    if material:
        ids=[k for k in idx if k==material or (len(material)>=6 and k.startswith(material))]
        if len(ids)!=1:
            raise ValueError("素材 ID 不存在或不唯一")
        material=ids[0]
    for ti,t in enumerate(d.get('tracks',[])):
        typed = {}
        for s in t.get('segments',[]):
            sid,mid=s['id'],s.get('material_id')
            cat,m=idx.get(mid,('missing',{}))
            typ=O.segment_kind(d,s,index=idx)
            typed[typ]=typed.get(typ,0)+1
            tw,sw=_window(s,'target'),_window(s,'source')
            if not tw:
                tw=[0,0]
            if mid:
                usage[mid].append(sid)
            path=m.get('path')
            if path:
                files[ntpath.normcase(path)].append(sid)
            if s.get('group_id'):
                groups[s['group_id']].append(sid)
            refs=s.get('extra_material_refs') or []
            for ref in dict.fromkeys(refs):
                related[ref].append(sid)
            for ref in dict.fromkeys([mid,*refs]):
                if ref not in idx:
                    missing.append({'segment':sid,'id':ref,'track':ti})
            if (track is not None and track is not t) or (chosen is not None and chosen is not s):
                continue
            if material and material!=mid and material not in refs:
                continue
            nested=(cat=='drafts' or bool(m.get('draft_path')) or m.get('category_name')=='compound'
                    or any(idx.get(r,('',))[0]=='drafts' for r in refs))
            if kind and kind!=typ and not (kind=='subtitle' and cat=='texts' and m.get('type')=='subtitle'
                    or kind=='compound' and nested):
                continue
            if at is not None and not tw[0]<=at<tw[1]:
                continue
            if (start is not None and tw[1]<=start) or (end is not None and tw[0]>=end):
                continue
            if filename and filename.casefold() not in str(path or '').casefold():
                continue
            if check_files and cat in ('videos','audios','photos') and not nested:
                checks=[('path',path)]
                if s.get('reverse'):
                    checks.append(('reverse_path',m.get('reverse_path')))
                if m.get('freeze') and isinstance(m['freeze'],dict):
                    checks.append(('source_material_path',m['freeze'].get('source_material_path')))
                rid=str(m.get('resource_id') or m.get('effect_id') or '')
                for key,raw in checks:
                    f=str(raw or '')
                    if f not in disk:
                        disk[f]=_file_status(f,project_root,rid)
                    if disk[f]!='available':
                        issue=dict(segment=sid,track=ti,path=f,status=disk[f])
                        if key!='path':
                            issue['field']=key
                        unresolved.append(issue)
            if summary:
                continue
            row=dict(id=sid,track=ti,kind=typ,material=mid,timeline=tw,source=sw)
            if nested:
                row['nested']=True
                child=next((idx[r][1].get('draft') for r in refs if r in idx and idx[r][0]=='drafts'),None)
                if child and 'tracks' in child:
                    row['compound']=dict(name=child.get('name'),duration=child.get('duration'),
                        tracks=len(child['tracks']),segments=sum(len(t0.get('segments',[])) for t0 in child['tracks']))
                else:
                    row['limitation']='未发现可读的内嵌时间线'
            if m.get('freeze'):
                row['freeze']=m['freeze']
            if s.get('reverse'):
                row['reverse_path']=m.get('reverse_path')
            if cat=='texts':
                row['text_type']=m.get('type')
            if cat=='audios':
                row['beats']=[v for ref in refs for v in (idx.get(ref,('',{}))[1].get('user_beats') or [])]
            if typ=='other':
                row['limitation']='主素材缺失或无法解析'
            if cat in ('videos','audios'):
                row['volume_db']=round(O.get_volume_db(s),3)
            if cat in ('videos','audios','photos') and m.get('local_material_id'):
                row['local_material_id']=m['local_material_id']
            for k in ('group_id','render_index','speed','reverse','visible','volume'):
                if k in s:
                    row[k]=s[k]
            if cat=='texts':
                inner=_text(m)
                row['text']=inner.get('text','')
                if detail:
                    row['styles']=inner.get('styles',[])
            if mid in idx:
                names[mid]=dict(category=cat,**(_brief(m) if not detail else {'data':m}))
            if refs:
                row['refs']=refs
                for ref in refs:
                    if ref in names or ref not in idx:
                        continue
                    c,mat=idx[ref]
                    names[ref]=dict(category=c,**({'data':mat} if detail else _brief(mat)))
            if detail:
                row['clip']=s.get('clip')
                row['keyframes']=s.get('common_keyframes',[])
                row['keyframe_refs']=s.get('keyframe_refs',[])
                row['layout']=s.get('responsive_layout')
            elif s.get('common_keyframes'):
                row['keyframes']=[x.get('property_type') for x in s['common_keyframes']]
            rows.append(row)
        tracks.append(dict(index=ti,id=t.get('id'),name=t.get('name',''),type=t.get('type'),
                           kinds=typed,count=len(t.get('segments',[])),**O.track_state(d,t)))
    report=dict(unit='us',id=d.get('id'),version=d.get('new_version'),duration=d.get('duration',0),
                fps=O.fps(d),canvas=list(O.canvas_size(d)),tracks=tracks,
                counts={'segments':sum(t['count'] for t in tracks),'materials':len(idx),
                        'shared':sum(len(uses)>1 for uses in usage.values()),'missing_refs':len(missing)})
    if check_files:
        report.update(files_checked=len(disk),file_issues=unresolved)
    if not summary:
        if material and material not in names:
            c,m=idx[material]
            names[material]=dict(category=c,**({'data':m} if detail else _brief(m)))
        full = all(x is None for x in [track,chosen,at,start,end,material,kind,filename])
        selected=set(names)
        if material:
            selected.add(material)
        keys={ntpath.normcase(idx[i][1]['path']) for i in selected if i in idx and idx[i][1].get('path')}
        gids={r.get('group_id') for r in rows}
        report.update(segments=rows,materials=names,missing_refs=missing,
                      usage={k:v for k,v in usage.items() if full or k in selected},
                      related_usage={k:v for k,v in related.items() if full or k in selected},
                      groups={k:v for k,v in groups.items() if full or k in gids},
                      files={k:v for k,v in files.items() if full or k in keys})
    return report
