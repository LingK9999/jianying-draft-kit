"""按需查询剪映已缓存的资源。只索引元数据，不加载或分发素材。"""
import json, os, sys
from pathlib import Path
from functools import lru_cache
from . import jy_ops as O, jy_effects as E, native as N

KINDS=('sticker','text_effect','bloom','font')

@lru_cache(maxsize=1)
def _names():
    return json.loads((Path(__file__).resolve().parents[1]/'config/local_names.json').read_text('utf8'))

def _versions(path):
    if not path.is_dir():
        return []
    return sorted((p for p in path.iterdir() if p.is_dir() and (p/'config.json').is_file()),
                  key=lambda p:p.stat().st_mtime_ns,reverse=True)

def _classify(p,rid):
    if (p/'effectStyle.json').is_file():
        return 'text_effect'
    try:
        doc=json.loads((p/'config.json').read_text('utf-8-sig'))
        kinds={x.get('type') for x in doc['effect']['Link']}
    except (KeyError,ValueError,TypeError,AttributeError,OSError):
        return None
    if 'TextStyle' in kinds or rid in _names()['text_effect']:
        return 'text_effect'
    if ('InfoSticker' in kinds or 'ScriptInfoSticker' in kinds) and (
        (p/'heycanInfo.json').is_file() or rid in _names()['sticker'] or
        any(x.get('path') and (p/x['path']).is_file() for x in doc['effect']['Link'])):
        return 'sticker'

def _system_font_dirs():
    return E.system_font_dirs()


def _fonts(cache,rid):
    def files(folder):
        if folder.is_dir():
            for p in folder.iterdir():
                if p.suffix.lower() in ('.ttf','.otf','.ttc') and p.is_file():
                    yield p
    if not rid:
        for path in _system_font_dirs():
            yield from (('',p) for p in files(path))
    base=cache/'effect'
    if base.is_dir():
        for item in ([base/rid] if rid else base.iterdir()):
            if item.name.isdecimal() and item.is_dir():
                for version in item.iterdir():
                    yield from ((item.name,p) for p in files(version))

def cached(kind,query='',rid=None):
    """查一个资源类型。ID 精确命中时不枚举其他资源。"""
    if kind not in KINDS:
        raise ValueError('资源类型无效')
    cache=Path(E.user_data_dir())/'Cache'
    names=_names().get(kind,{})
    if rid is not None and not str(rid).isdecimal():
        raise ValueError('资源 ID 应为纯数字')
    result=[]
    if rid is not None:
        rid=str(rid)
    def add(key,name,p):
        if not query or query.casefold() in (key+' '+name).casefold():
            result.append(dict(resource_id=key,name=name,path=p.as_posix(),kind=kind))
    if kind=='font':
        for key,p in _fonts(cache,rid):
            add(key,p.stem,p)
    else:
        base=cache/('effect' if kind=='bloom' else 'artistEffect')
        keys=[str(rid)] if rid else names if kind=='bloom' else (
            [p.name for p in base.iterdir() if p.name.isdecimal()] if base.is_dir() else [])
        for key in keys:
            for p in _versions(base/key):
                if (kind=='bloom' and key in names) or (kind!='bloom' and _classify(p,key)==kind):
                    add(key,names.get(key,key),p)
                    break
    return sorted(result,key=lambda a:(a['name'].isdigit(),a['name'].casefold(),a['path']))

def _pick(kind,name):
    name=str(name).strip()
    rid=name if name.isdecimal() else next((k for k,v in _names().get(kind,{}).items() if v==name),None)
    found=cached(kind,'' if rid else name,rid)
    hits=found if rid else [r for r in found if r['name'].casefold()==name.casefold()]
    if len(hits)!=1:
        raise ValueError('本地资源缺失或重名，请先查询 resources 再指定准确名称或资源 ID')
    return hits[0]

def list_assets(d,kind=None,query=''):
    """列出当前时间线正在使用的资源、路径、ID 与关联片段，不扫描磁盘。"""
    idx=O.mat_index(d)
    rows={}
    def record(cat,m,s):
        name=m.get('name') or m.get('material_name') or ''
        key=str(m.get('resource_id') or m.get('effect_id') or m.get('sticker_id') or '')
        path=m.get('path') or ''
        typ=m.get('type') or cat
        if kind and kind not in (cat,typ) or not (name or key or path):
            return
        if query.casefold() not in (name+' '+key+' '+path).casefold():
            return
        item=rows.setdefault((cat,key,path,name),dict(kind=typ,category=cat,resource_id=key,name=name,path=path,segments=[]))
        if not item['segments'] or item['segments'][-1]!=s['id']:
            item['segments'].append(s['id'])
    for t in d.get('tracks',[]):
        for s in t.get('segments',[]):
            for r in dict.fromkeys([s.get('material_id'),*(s.get('extra_material_refs') or [])]):
                if r not in idx:
                    continue
                cat,m=idx[r]
                if cat=='texts':
                    record('font',dict(name=m.get('font_name'),resource_id=m.get('font_id'),path=m.get('font_path')),s)
                    for st in N._content(m).get('styles',[]):
                        f=st.get('font') or {}
                        if f.get('path') and f['path']!=m.get('font_path'):
                            record('font',dict(path=f['path'],resource_id=f.get('id')),s)
                elif cat=='material_animations':
                    for anim in m.get('animations',[]):
                        record('animation',anim,s)
                else:
                    record(cat,m,s)
    return list(rows.values())

def _sticker(d,name):
    hit=_pick('sticker',name)
    return dict(id=O.new_id(),type='sticker',sticker_id=hit['resource_id'],source_platform=1,
                cycle_setting=True,platform='all',check_flag=1,**{k:hit[k] for k in ('resource_id','name','path')})

def add_sticker(d,name,start,duration,track=None,x=0,y=0,scale=1,rotation=0,opacity=1):
    """从本地缓存创建可编辑贴纸，name 可为资源 ID。位置按画布中心像素。"""
    if scale<=0 or not 0<=opacity<=1 or int(start)<0 or int(duration)<=0:
        raise ValueError('贴纸参数越界')
    m=_sticker(d,name)
    t=E._free_track(d,'sticker',int(start),int(duration)) if track is None else O._track(d,track)
    N._unlocked(t)
    if t['type'] not in ('sticker','mixed'):
        raise ValueError('需要贴纸轨或混排轨')
    s=E._track_seg(d,t,start,duration,m['id'],14000)
    N._check_windows(t,{s['id']:s['target_timerange']})
    d['materials'].setdefault('stickers',[]).append(m)
    s.update(extra_material_refs=[],clip={'flip':{},'rotation':rotation,'alpha':opacity})
    O.set_position(d,s,x,y)
    O.set_scale(d,s,scale)
    O.recalc_duration(d)
    return s

def replace_sticker(d,seg,name):
    """替换贴纸资源，保留片段变换、时长和关键帧。"""
    t,s=O.find_segment(d,seg)
    N._unlocked(t)
    if O.segment_kind(d,s)!='sticker':
        raise ValueError('目标不是贴纸')
    m=_sticker(d,name)
    src=O.mat_index(d)[s['material_id']][1]
    dst=N._isolate(d,s,'stickers',src)
    m['id']=dst['id']
    dst.clear()
    dst.update(m)
    return s
