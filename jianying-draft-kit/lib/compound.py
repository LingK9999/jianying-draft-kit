"""原生组合与内嵌复合片段。仅处理可追溯的时间线引用。"""
from copy import deepcopy
from . import jy_ops as O, native as N
from .segment_builder import add_companion_materials, build_video_segment

def _segments(d):
    return (s for t in d['tracks'] for s in t.get('segments',[]))

def _selection(d,segments):
    if not isinstance(segments,list) or not segments or not all(isinstance(k,str) for k in segments):
        raise ValueError('请传入片段 ID 列表')
    pairs=[O.find_segment(d,k) for k in segments]
    if len({s['id'] for t,s in pairs})!=len(pairs):
        raise ValueError('片段选择重复')
    for t,s in pairs:
        N._unlocked(t)
    return pairs

def _blank(d):
    return dict(id=O.new_id(),version=d.get('version',360000),new_version=d.get('new_version',''),
                config={},canvas_config={},materials={},keyframes={},platform={},last_modified_platform={},path='')

def group_segments(d,segments):
    """建立可在剪映内解除的普通组合，保留各片段与轨道。"""
    pairs=_selection(d,segments)
    if len(pairs)<2 or any(s.get('group_id') for t,s in pairs):
        raise ValueError('请选择至少两个未分组片段')
    group=dict(id=O.new_id(),group_members=[s['id'] for t,s in pairs],is_expand=True,
               material_draft=dict(id=O.new_id(),type='composition',combination_type='none',draft=_blank(d)))
    # 老协议（110）的工程里 group_container 可能是 null，不是缺省
    if not isinstance(d.get('group_container'),dict):
        d['group_container']={}
    d['group_container'].setdefault('groups',[]).append(group)
    for t,s in pairs:
        s['group_id']=group['id']
    return group

def list_groups(d):
    """根据实际片段列出普通组合。"""
    ids={}
    for s in _segments(d):
        if s.get('group_id'):
            ids.setdefault(s['group_id'],[]).append(s['id'])
    return ids

def ungroup_segments(d,seg):
    """根据任一成员解除普通组合。"""
    gid=O._seg(d,seg).get('group_id')
    if not gid:
        raise ValueError('该片段未分组')
    groups=(d.get('group_container') or {}).get('groups',[])
    group=next((g for g in groups if g['id']==gid),None)
    pairs=_selection(d,list_groups(d)[gid])
    if group and set(group.get('group_members',[]))!={s['id'] for t,s in pairs}:
        raise ValueError('组合有嵌套或成员不一致，请在剪映中解除')
    if group:
        groups.remove(group)
    for t,s in pairs:
        s.pop('group_id',None)
    return [s for t,s in pairs]

def _ref_ids(s):
    return [s['material_id'],*(s.get('extra_material_refs') or [])]

def _child(d,s):
    refs=[m for _,m in O.ref_materials(d,s,'drafts')]
    cat,m=O.mat_index(d)[s['material_id']]
    if cat=='drafts':
        refs.append(m)
    if len(refs)!=1 or not isinstance(refs[0].get('draft'),dict) or 'tracks' not in refs[0]['draft']:
        raise ValueError('目标不是可读取的单个内嵌子草稿')
    from .draft_io import normalize_tracks
    return refs[0],normalize_tracks(refs[0]['draft'])

def get_compound(d,seg,detail=False,summary=False):
    """在内嵌子时间线内做结构分析，时码相对复合片段。"""
    from .analysis import analyze
    _,child=_child(d,O._seg(d,seg))
    return analyze(child,detail=detail,summary=summary)

def _independent(d,s):
    m,c=_child(d,s)
    if m.get('type')!='combination' or O._ref_count(d,m['id'])!=1 or not c.get('id'):
        raise ValueError('共享子草稿或未知复合类型不支持直接编辑')
    if any(r is not m and ((r.get('draft') or {}).get('id')==c['id'] or
           (m.get('combination_id') and r.get('combination_id')==m['combination_id']))
           for r in d['materials'].get('drafts',[])):
        raise ValueError('复合片段有联动引用，请先在剪映中解除')
    return m,c

def edit_compound(d,seg,operations):
    """对子时间线执行一批 ops。固定总时长和画布，超出时整批拒绝写入。"""
    from .jy_cli import run_ops
    from .batch import _check,_snapshot
    t,s=O.find_segment(d,seg)
    N._unlocked(t)
    m,c=_independent(d,s)
    if not operations or not isinstance(operations,list):
        raise ValueError('需要子草稿操作数组')
    copy=deepcopy(c)
    run_ops(copy,operations,out=None)
    O.finalize(copy)
    _check(copy,_snapshot(c))
    if any(c.get(k)!=copy.get(k) for k in ('duration','canvas_config','fps')):
        raise ValueError('子草稿总时长、画布和帧率必须保持不变')
    m['draft']=copy
    return s

def _transfer(src,dst,items):
    """复制选择中用到的伴生素材，保留同一时间线内的共享关系。"""
    idx=O.mat_index(src)
    taken={ref for s in items for ref in _ref_ids(s)}
    if taken-idx.keys():
        raise ValueError('选择中有缺失素材')
    selected={s['id'] for s in items}
    used={ref for s in _segments(src) if s['id'] not in selected for ref in _ref_ids(s)}
    existing=O.mat_index(dst)
    for rid,(cat,m) in idx.items():
        if rid not in taken:
            continue
        if rid in existing:
            if existing[rid]!=(cat,m):
                raise ValueError('素材 ID 冲突，无法安全展开')
            continue
        dst['materials'].setdefault(cat,[]).append(deepcopy(m))
    moved=taken-used
    for cat,items0 in src['materials'].items():
        if items0 and isinstance(items0,list):
            src['materials'][cat]=[x for x in items0 if not isinstance(x,dict) or x.get('id') not in moved]

def _relocate(s,delta):
    r=s['target_timerange']
    r['start']=r.get('start',0)+delta

def _supported(s):
    if s.get('group_id') or s.get('keyframe_refs') or s.get('linkage_id'):
        raise ValueError('先解除组合、联动或外部关键帧依赖')
    if any(k.get('material_id') or any(p.get('graphID') or p.get('graph_id') for p in k.get('keyframe_list',[]))
           for k in s.get('common_keyframes',[])):
        raise ValueError('不支持跨素材或外部曲线依赖')

def make_compound(d,segments,name=None):
    """把所选视频、文字、贴纸或音频封装为原生复合片段。至少包含一段画面，锚点轨范围须空闲。"""
    pairs=_selection(d,segments)
    ids={s['id'] for t,s in pairs}
    idx=O.mat_index(d)
    items=[s for s in _segments(d) if s['id'] in ids]
    for s in items:
        _supported(s)
        if O.segment_kind(d,s,index=idx) not in ('video','photo','text','audio','sticker'):
            raise ValueError('此类型暂不支持移入子草稿')
        if any(cat=='drafts' for cat,m in O.ref_materials(d,s,index=idx)):
            raise ValueError('不封装已有子草稿')
    if d.get('relationships'):
        raise ValueError('工程存在额外联动关系，暂不封装')
    anchor=next((t for t in d['tracks'] if any(s['id'] in ids and O.segment_kind(d,s,index=idx)
                 in ('video','photo') for s in t.get('segments',[]))),None)
    if not anchor:
        raise ValueError('至少包含一个视频或图片片段')
    begin=min(s['target_timerange'].get('start',0) for s in items)
    end=max(s['target_timerange'].get('start',0)+O._seg_dur(s) for s in items)
    n=end-begin
    for t in d['tracks']:
        prev=None
        for s in sorted(t.get('segments',[]),key=lambda s:s['target_timerange'].get('start',0)):
            if s['id'] in ids and prev and prev['id'] not in ids and O.get_ref(d,prev,'transitions'):
                raise ValueError('选择包含外部转场的后一段')
            if prev and prev['id'] in ids and s['id'] not in ids and O.get_ref(d,prev,'transitions'):
                raise ValueError('选择包含外部转场的前一段')
            prev=s
            if t is anchor and s['id'] not in ids:
                a=s['target_timerange'].get('start',0)
                if a<end and a+O._seg_dur(s)>begin:
                    raise ValueError('复合片段会覆盖未选中的片段')
        if prev and prev['id'] in ids and O.get_ref(d,prev,'transitions'):
            raise ValueError('末段存在悬空转场')
    count=max(d.setdefault('config',{}).get('combination_max_index',1),1)
    name=name or '复合片段'+str(count)
    child=_blank(d)
    child.update(name=name,duration=n,fps=O.fps(d),canvas_config=deepcopy(d['canvas_config']),
                 config=dict(maintrack_adsorb=False),render_index_track_mode_on=d.get('render_index_track_mode_on',True),
                 mixed_track_mode_on=d.get('mixed_track_mode_on',False),tracks=[])
    _transfer(d,child,items)
    for t in d['tracks']:
        selected=[s for s in t.get('segments',[]) if s['id'] in ids]
        if selected:
            tr=deepcopy({k:v for k,v in t.items() if k!='segments'})
            tr['segments']=selected
            if t is anchor:
                tr.pop('flag',None)
            for s in selected:
                _relocate(s,-begin)
            child['tracks'].append(tr)
            t['segments']=[s for s in t['segments'] if s['id'] not in ids]
    O.finalize(child)
    w,h=O.canvas_size(d)
    mat=dict(id=O.new_id(),type='combination',combination_id=O.new_id(),combination_type='none',draft=child)
    v=dict(id=O.new_id(),type='video',duration=n,width=w,height=h,path='',material_id='',material_name=name,
           extra_type_option=2,crop={},check_flag=62978047,is_unified_beauty_mode=True,is_set_beauty_mode=True)
    mats=d['materials']
    mats.setdefault('videos',[]).append(v)
    mats.setdefault('drafts',[]).append(mat)
    refs=[mat['id'],*add_companion_materials(mats)]
    for cat,typ in [('placeholder_infos','placeholder_info'),('material_colors',None)]:
        m=dict(id=O.new_id())
        if typ:
            m.update(type=typ,meta_type='none')
        mats.setdefault(cat,[]).append(m)
        refs.append(m['id'])
    outer=build_video_segment(v['id'],refs,0,1)
    outer.update(target_timerange=dict(start=begin,duration=n),source_timerange=dict(start=0,duration=n))
    anchor['segments'].append(outer)
    anchor['segments'].sort(key=lambda s:s['target_timerange'].get('start',0))
    d['config']['combination_max_index']=count+1
    O.finalize(d)
    return outer

def expand_compound(d,seg):
    """展开无外层裁切、变换和效果的复合片段，优先恢复原轨，冲突时拒绝写入。"""
    t,s=O.find_segment(d,seg)
    N._unlocked(t)
    _supported(s)
    m,c=_independent(d,s)
    src=s.get('source_timerange') or {}
    clip=s.get('clip') or {}
    if (src.get('start',0) or src.get('duration')!=c['duration'] or O._seg_dur(s)!=c['duration']
        or s.get('common_keyframes') or s.get('reverse') or s.get('speed',1)!=1 or s.get('volume',1)!=1
        or not s.get('visible',True) or clip.get('alpha',1)!=1 or clip.get('rotation') or any((clip.get('flip') or {}).values())
        or any((clip.get('transform') or {}).values()) or any(v!=1 for v in (clip.get('scale') or {}).values())
        or c.get('group_container',{}).get('groups') or c.get('relationships')):
        raise ValueError('外层有变换、裁切或内部组合依赖，拒绝有损展开')
    for cat,r in O.ref_materials(d,s):
        if (cat not in ('drafts','canvases','speeds','placeholder_infos','material_colors','sound_channel_mappings','vocal_separations')
             or cat=='canvases' and (r.get('color') or r.get('type')!='canvas_color')
             or cat=='speeds' and r.get('mode')):
            raise ValueError('外层含附加属性，拒绝有损展开')
    vm=O.mat_index(d)[s['material_id']][1]
    if any(vm.get('crop',{}).values()) or vm.get('crop_angle'):
        raise ValueError('外层有裁剪')
    if c.get('canvas_config',{}).get('width')!=O.canvas_size(d)[0] or c.get('canvas_config',{}).get('height')!=O.canvas_size(d)[1]:
        raise ValueError('子草稿与主工程画布不一致')
    ids={p['id'] for p in _segments(d)}
    items=list(_segments(c))
    for p in items:
        _supported(p)
        if p['id'] in ids:
            raise ValueError('子片段 ID 冲突')
    tracks={tr['id']:tr for tr in d['tracks']}
    O.delete_segment(d,s)
    if not O._ref_count(d,vm['id']):
        d['materials']['videos'].remove(vm)
    _transfer(c,d,items)
    for tr in c['tracks']:
        dest=tracks.get(tr['id'])
        if not dest:
            dest=deepcopy({k:v for k,v in tr.items() if k!='segments'})
            dest['segments']=[]
            if dest['type']=='video':
                dest['flag']=2
            d['tracks'].append(dest)
        N._unlocked(dest)
        if tr['type']!=dest['type']:
            raise ValueError('原轨道的类型已改变')
        for p in tr.get('segments',[]):
            _relocate(p,s['target_timerange'].get('start',0))
            dest.setdefault('segments',[]).append(p)
        N._check_windows(dest,{p['id']:p['target_timerange'] for p in tr.get('segments',[])})
        dest['segments'].sort(key=lambda p:p['target_timerange'].get('start',0))
    O.finalize(d)
    return items

def duplicate_segment(d,seg,start,track=None):
    """复制视频、图片、音频、文字或贴纸为独立可改片段。默认同轨，明确指定新起点。"""
    source,s=O.find_segment(d,seg)
    _supported(s)
    t=source if track is None else O._track(d,track)
    N._unlocked(t)
    kind=O.segment_kind(d,s)
    expected={'photo':'video','video':'video','text':'text','sticker':'sticker','audio':'audio'}.get(kind)
    if not expected or t['type']!=expected and not (t['type']=='mixed' and expected!='audio'):
        raise ValueError('片段类型与目标轨道不兼容')
    refs=O.ref_materials(d,s)
    if len(refs)!=len(s.get('extra_material_refs') or []) or any(c in ('transitions','drafts') for c,m in refs):
        raise ValueError('存在缺失引用、转场或子草稿，不直接复制')
    clone=deepcopy(s)
    clone.update(id=O.new_id(),extra_material_refs=[])
    clone['target_timerange']['start']=int(start)
    N._check_windows(t,{clone['id']:clone['target_timerange']},[clone])
    for k in clone.get('common_keyframes') or []:
        k['id']=O.new_id()
        for p in k.get('keyframe_list',[]):
            p['id']=O.new_id()
    if kind in ('text','sticker'):
        cat,m=O.mat_index(d)[s['material_id']]
        m=deepcopy(m)
        clone['material_id']=m['id']=O.new_id()
        d['materials'][cat].append(m)
    seen={}
    for cat,m in refs:
        if m['id'] in seen:
            clone['extra_material_refs'].append(seen[m['id']])
            continue
        r=deepcopy(m)
        r['id']=seen[m['id']]=O.new_id()
        if r.get('constant_material_id'):
            r['constant_material_id']=O.new_id()
        for it in r.get('mark_items') or []:
            it['id']=O.new_id()
        O._attach(d,clone,cat,r)
    t.setdefault('segments',[]).append(clone)
    t['segments'].sort(key=lambda p:p['target_timerange'].get('start',0))
    O.recalc_duration(d)
    return clone

def _split_overlay(d,s,offset):
    dur=O._seg_dur(s)
    cut=O._frames(d,offset)
    if not 0<cut<dur:
        raise ValueError('分割点需位于片段内部')
    if s.get('common_keyframes') or any(cat in ('material_animations','time_marks') for cat,m in O.ref_materials(d,s)):
        raise ValueError('带动画、关键帧或标记的叠层暂不自动切分')
    m=O.mat_index(d)[s['material_id']][1]
    if any(any((m.get(k) or {}).get(x) for x in ('text','start_time','end_time')) for k in ('words','current_words')):
        raise ValueError('逐字字幕需要独立分词时间')
    a=s['target_timerange'].get('start',0)
    s['target_timerange']['duration']=min(cut,dur-cut)
    try:
        back=duplicate_segment(d,s,a+cut)
    except Exception:
        s['target_timerange']['duration']=dur
        raise
    s['target_timerange']['duration']=cut
    back['target_timerange']['duration']=dur-cut
    O.recalc_duration(d)
    return s,back
