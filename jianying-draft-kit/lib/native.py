"""Composable edits on draft data. Time is in microseconds. No project I/O."""
from pathlib import Path
from copy import deepcopy
import json
import math
import re
import uuid
from . import jy_ops as O

def _unlocked(t):
    if t.get('attribute',0) & 4:
        raise ValueError('轨道已锁定，请先明确解锁')

def add_track(d,kind,name='',index=None):
    """新建指定类型的轨道。默认追加，返回可用 as 记名的轨道。"""
    if kind not in ('video','audio','text','sticker','effect','filter','adjust'):
        raise ValueError('未知轨道类型')
    tracks=d['tracks']
    if index is None:
        index=len(tracks)
    if not 0<=index<=len(tracks):
        raise ValueError('插入位置越界')
    t=dict(id=O.new_id(),type=kind,name=name,is_default_name=not bool(name),segments=[],attribute=0)
    if d.get('mixed_track_mode_on') and kind!='audio':
        t['type']='mixed'
    if t['type']=='mixed' or (kind=='video' and any(x.get('type')=='video' for x in tracks)):
        t['flag']=2
    elif kind=='text':
        t['flag']=1
    tracks.insert(index,t)
    return t

def move_track(d,track,index):
    """将轨道移到指定序号，从 0 开始。"""
    t=O._track(d,track)
    _unlocked(t)
    if type(index)!=int or not 0<=index<len(d['tracks']):
        raise ValueError('目标轨道序号越界')
    d['tracks'].remove(t)
    d['tracks'].insert(index,t)
    return t

def remove_track(d,track):
    """仅删除空轨道，避免连带删除片段。"""
    t=O._track(d,track)
    _unlocked(t)
    if t.get('segments'):
        raise ValueError('只允许删除空轨道')
    d['tracks'].remove(t)
    return t['id']

def rename_track(d,track,name):
    """修改轨道名称。"""
    t=O._track(d,track)
    _unlocked(t)
    t.update(name=name,is_default_name=not bool(name))
    return t

def _check_windows(t,updates,extra=()):
    spans=[]
    for s in list(t.get('segments',[]))+list(extra):
        r=updates.get(s['id'],s['target_timerange'])
        a,b=r.get('start',0),r['duration']
        if a<0 or b<=0:
            raise ValueError('片段时长或起点越界')
        spans.append((a,a+b,s['id']))
    spans.sort()
    for (a,b,i),(x,y,j) in zip(spans,spans[1:]):
        if b>x and (i in updates or j in updates):
            raise ValueError('同轨片段重叠 %s / %s' % (i,j))

def move_group(d,segments,delta):
    """只把指定的一组片段跨轨同步移动 delta 微秒。拒绝同轨碰撞和负起点。"""
    if not isinstance(segments,list) or not segments or type(delta)!=int:
        raise ValueError('需给出片段 ID 列表和整数 delta')
    tracks,updates,moving={},{},[]
    for key in segments:
        t,s=O.find_segment(d,key)
        _unlocked(t)
        if s['id'] in updates:
            raise ValueError('片段重复')
        r=s['target_timerange']
        tracks[t['id']]=t
        updates[s['id']]=dict(r,start=r.get('start',0)+delta)
        moving.append(s)
    for t in tracks.values():
        _check_windows(t,updates)
    for s in moving:
        s['target_timerange']=updates[s['id']]
    for t in tracks.values():
        t['segments'].sort(key=lambda s:s['target_timerange'].get('start',0))
    O.recalc_duration(d)
    return moving

def move_to_track(d,seg,track,start=None):
    """移到另一条同类型轨道，可指定新的时间线起点。"""
    old,s=O.find_segment(d,seg)
    new=O._track(d,track)
    _unlocked(old)
    _unlocked(new)
    if old is new:
        if start is not None:
            move_group(d,[s['id']],start-s['target_timerange'].get('start',0))
        return s
    kind=O.segment_kind(d,s)
    if kind=='photo':
        kind='video'
    if new['type']!=kind and not (new['type']=='mixed' and kind!='audio'):
        raise ValueError('目标轨道与片段类型不一致')
    r=dict(s['target_timerange'])
    if start is not None:
        r['start']=int(start)
    _check_windows(new,{s['id']:r},[s])
    old['segments'].remove(s)
    s.update(target_timerange=r,track_attribute=new.get('attribute',0))
    new['segments'].append(s)
    new['segments'].sort(key=lambda v:v['target_timerange'].get('start',0))
    return s

def _ref_users(d,mid):
    return [s for t in d['tracks'] for s in t.get('segments',[])
            if mid==s.get('material_id') or mid in (s.get('extra_material_refs') or [])]

def _isolate(d,s,cat,m):
    if len(_ref_users(d,m['id']))<=1:
        return m
    clone=deepcopy(m)
    clone['id']=O.new_id()
    d['materials'][cat].append(clone)
    if s.get('material_id')==m['id']:
        s['material_id']=clone['id']
    if m['id'] in (s.get('extra_material_refs') or []):
        s['extra_material_refs']=[clone['id'] if x==m['id'] else x for x in s['extra_material_refs']]
    return clone

def replace_media(d,seg,path,all_refs=False,name=None):
    """替换实际媒体引用；保留源入出点、变速、片段 ID、动画和关键帧。all_refs 仅涵盖同一素材 ID。"""
    s=O._seg(d,seg)
    cat,old=O.mat_index(d)[s['material_id']]
    if (cat not in ('videos','audios','photos') or old.get('draft_path') or old.get('category_name')=='compound'
            or old.get('freeze') or s.get('reverse') or O.get_ref(d,s,'drafts')):
        raise ValueError('仅支持普通本地视频、图片和音频，定格、倒放或复合片段需单独处理')
    p=Path(path).resolve(strict=True)
    w,h,dur,audio=O.probe_media(p)
    photo=p.suffix.lower() in O._IMG_EXT
    if cat=='audios':
        if not audio or photo:
            raise ValueError('文件没有音轨')
    elif photo!=(old.get('type')=='photo' or cat=='photos') or not w or not h:
        raise ValueError('请按原类型替换视频或图片')
    targets=_ref_users(d,old['id']) if all_refs else [s]
    for target in targets:
        track,_=O.find_segment(d,target)
        _unlocked(track)
        if (target.get('reverse') or old.get('freeze') or O.get_ref(d,target,'drafts')
                or target.get('material_id')!=old['id']):
            raise ValueError('定格、倒放或复合引用需要单独处理')
        src=target.get('source_timerange') or {}
        start=src.get('start',0)
        stop=start+src.get('duration',target['target_timerange']['duration'])
        if not photo and (start<0 or stop>dur):
            raise ValueError('素材不足，需要覆盖源时间 %d–%d μs，实长 %d μs' % (start,stop,dur))
        for prop in target.get('common_keyframes') or []:
            for k in prop.get('keyframe_list') or []:
                if not start<=k.get('time_offset',0)<=stop:
                    raise ValueError('关键帧超出取材区间')
    # Allocate a new local media identity so the previous source stays in the bin.
    m=deepcopy(old)
    if old.get('has_sound_separated') or old.get('type')=='video_original_sound':
        raise ValueError('已分离原声，需单独核对音视频配对后处理')
    m.update(id=O.new_id(),local_material_id=str(uuid.uuid4()),path=p.as_posix(),duration=dur)
    for key in ('unique_id','video_id','file_Path','media_path','reverse_path','proxy_path','audio_path','video_path','md5','check_flag'):
        m.pop(key,None)
    if cat=='audios':
        rid=str(uuid.uuid4())
        m.update(type='extract_music',name=name or p.name,category_name='local',music_id=rid,resource_id=rid)
    else:
        m.update(material_name=name or p.name,material_id='',width=w,height=h,has_audio=audio,category_name='local')
    d['materials'][cat].append(m)
    for target in targets:
        target['material_id']=m['id']
    return s

def _utf16(text):
    return len(text.encode('utf-16-le'))//2

def _content(mat):
    raw=mat.get('content') or '{}'
    if isinstance(raw,dict):
        return deepcopy(raw)
    try:
        obj=json.loads(raw)
    except ValueError:
        return {'text':raw}
    if not isinstance(obj,dict):
        raise ValueError('不支持的文本内容格式')
    return obj

def set_text(d,seg,text=None,size=None,color=None,font_path=None,font_id=None,font_name=None,
             x=None,y=None,style_ranges=None):
    """编辑原生文本；x/y 为画布中心偏移像素。多样式换长需明确 UTF-16 style_ranges。"""
    t,s=O.find_segment(d,seg)
    _unlocked(t)
    cat,original=O.mat_index(d)[s['material_id']]
    if cat!='texts':
        raise ValueError('只支持原生文字或字幕段')
    m=deepcopy(original)
    inner=_content(m)
    prior=inner.get('text','')
    text=prior if text is None else text
    if not isinstance(text,str) or not text:
        raise ValueError('文本不能为空')
    length=_utf16(text)
    styles=inner.get('styles') or [{'size':8,'fill':{'content':{'render_type':'solid','solid':{'color':[1.,1.,1.]}}}}]
    if style_ranges is not None:
        if len(style_ranges)!=len(styles):
            raise ValueError('样式区间数量不匹配')
        bounds={0}
        n=0
        for c in text:
            n+=_utf16(c)
            bounds.add(n)
        for style,(a,b) in zip(styles,style_ranges):
            if a not in bounds or b not in bounds or a>=b:
                raise ValueError('样式区间不在 UTF-16 字符边界内')
            style['range']=[a,b]
    elif len(styles)==1:
        styles[0]['range']=[0,length]
    elif length!=_utf16(prior):
        raise ValueError('多样式文本长度改变，请传 style_ranges')
    elif text!=prior:
        bounds={0}
        at=0
        for c in text:
            at+=_utf16(c)
            bounds.add(at)
        if any(any(n not in bounds for n in s0.get('range',[])) for s0 in styles):
            raise ValueError('样式区间切断 UTF-16 字符，请传 style_ranges')
    if size is not None:
        if not math.isfinite(size) or size<=0:
            raise ValueError('字号必须是正数')
        m.update(font_size=size,text_size=int(size*2.5))
    if color is not None:
        if not re.fullmatch('#[a-fA-F0-9]{6}',color):
            raise ValueError('颜色格式应为 #RRGGBB')
        rgb=[int(color[i:i+2],16)/255.0 for i in (1,3,5)]
        m.update(text_color=color,use_effect_default_color=False)
    if font_path is not None:
        f=Path(font_path).resolve(strict=True)
        m.update(font_path=f.as_posix(),font_name=font_name or f.stem,
                 font_id=font_id or '',font_resource_id=font_id or '',font_source_platform=0)
    elif font_id is not None or font_name is not None:
        raise ValueError('修改字体需要指定 font_path')
    for style in styles:
        if color is not None:
            style['fill']={'content':{'render_type':'solid','solid':{'color':rgb}}}
        if size is not None:
            style['size']=size
        if font_path is not None:
            style['font']={'path':m['font_path'],'id':m['font_id']}
    inner.update(text=text,styles=styles)
    if text!=prior and any(m.get(k) for k in ('words','current_words')):
        for k in ('words','current_words'):
            if isinstance(m.get(k),dict) and any(m[k].get(field) for field in ('text','start_time','end_time')):
                raise ValueError('字幕含逐字时码，不能直接覆盖文案')
    m.update(content=json.dumps(inner,ensure_ascii=False),name=text)
    if x is not None or y is not None:
        O.set_position(d,s,x=x,y=y)
    dest=_isolate(d,s,cat,original)
    m['id']=dest['id']
    dest.update(m)
    return s

def add_text(d,text,start,duration,track=None,size=8,color='#ffffff',font_path=None,
             font_id=None,font_name=None,x=0,y=0):
    """创建可编辑原生文字段。默认新建独立文字轨。"""
    if start<0 or duration<=0:
        raise ValueError('时间范围无效')
    t=add_track(d,'text') if track is None else O._track(d,track)
    _unlocked(t)
    if t['type'] not in ('text','mixed'):
        raise ValueError('文字需要文字轨或混排轨')
    m=dict(id=O.new_id(),type='text',add_type=0,alignment=1,global_alpha=1.0,combo_info={'text_templates':[]})
    s=dict(id=O.new_id(),material_id=m['id'],extra_material_refs=[],render_index=14000,
           source_timerange=None,speed=1.0,volume=1.0,visible=True,common_keyframes=[],keyframe_refs=[],
           target_timerange=dict(start=int(start),duration=int(duration)),
           uniform_scale={'on':True,'value':1.0},clip=dict(alpha=1.0,rotation=0.0,
           scale={'x':1.0,'y':1.0},transform={'x':0.0,'y':0.0},flip={'horizontal':False,'vertical':False}))
    _check_windows(t,{s['id']:s['target_timerange']},[s])
    d.setdefault('materials',{}).setdefault('texts',[]).append(m)
    t['segments'].append(s)
    t['segments'].sort(key=lambda u:u['target_timerange'].get('start',0))
    set_text(d,s,text,size,color,font_path,font_id,font_name,x,y)
    O.recalc_duration(d)
    return s


def _effect_values(fx,params):
    names={p['name']:p for p in fx.get('adjust_params') or [] if 'name' in p}
    for key,value in params.items():
        if key not in names:
            raise ValueError('未知特效参数 %s，可用 %s'%(key,list(names)))
        if not isinstance(value,(int,float)) or not math.isfinite(value):
            raise ValueError('特效参数需要有限数值')
        if key=='effects_adjust_blur' and not 0<=value<=1:
            raise ValueError('模糊强度应在 0 到 1 之间')
        names[key]['value']=value


def add_video_effect(d,name,start,duration,params=None):
    """用本机缓存创建独立的全局画面特效片段。params 采用原始参数名及值。"""
    from . import jy_effects as E
    if start<0 or duration<=0:
        raise ValueError('时间范围无效')
    # Prefer the track-level variant with the same target type as the editor.
    try:
        fx=E.resource('video_effect',name,{'apply_target_type':2})
    except E.ResourceMissing:
        if name in ('模糊','马赛克'):
            raise
        fx=E.resource('video_effect',name)
    src=next(r['template'] for r in E.templates()['video_effect']
             if r.get('name')==name and r['template'].get('resource_id')==fx.get('resource_id'))
    fx.update(id=O.new_id(),type='video_effect',value=src.get('_sample_value',1.0),
              adjust_params=deepcopy(src.get('_sample_adjust_params') or fx.get('adjust_params') or []))
    for p in fx['adjust_params']:
        if 'default_value' in p:
            p['value']=p['default_value']
    _effect_values(fx,params or {})
    t=E._free_track(d,'effect',start,duration)
    d['materials'].setdefault('video_effects',[]).append(fx)
    render=max([10999]+[s.get('render_index',0) for u in d['tracks'] for s in u.get('segments',[])
                        if 11000<=s.get('render_index',0)<12000])+1
    s=E._track_seg(d,t,start,duration,fx['id'],render)
    O.recalc_duration(d)
    return s


def _fx(d,seg,effect_id):
    s=O._seg(d,seg)
    idx=O.mat_index(d)
    matches=[idx[i] for i in [s['material_id']]+(s.get('extra_material_refs') or [])
             if i in idx and (not effect_id or effect_id==i) and idx[i][1].get('type')=='video_effect']
    if len(matches)!=1:
        raise ValueError('需要唯一的原生画面特效，可用 effect_id 指定')
    return s,*matches[0]


def get_effect_params(d,seg,effect_id=None):
    """返回效果作用对象、作用区间、参数和蒙版引用。"""
    s,cat,m=_fx(d,seg,effect_id)
    return dict(effect_id=m['id'],scope='track' if m['id']==s['material_id'] else 'clip',
                target=s['id'],range=s['target_timerange'],apply_target_type=m.get('apply_target_type'),
                params=deepcopy(m.get('adjust_params',[])),masks=deepcopy(m.get('effect_mask',[])))


def set_effect_params(d,seg,params,effect_id=None):
    """修改已存在的画面特效参数，其他片段使用同一特效时为当前段复制一份。"""
    s,cat,m=_fx(d,seg,effect_id)
    _unlocked(O.find_segment(d,s)[0])
    new=deepcopy(m)
    _effect_values(new,params)
    _isolate(d,s,cat,m)['adjust_params']=new['adjust_params']
    return s


def _mask_points(s,mask,positions,w,h):
    mid=mask['constant_material_id']
    keys=s.get('common_keyframes') or []
    keys=[k for k in keys if k.get('material_id')!=mid or k['property_type'] not in
          ('KFTypeCommonMaskPositionX','KFTypeCommonMaskPositionY')]
    existing=-1
    for t,x,y in positions:
        if type(t) is not int or t<=existing or t>s['target_timerange']['duration']:
            raise ValueError('蒙版关键帧需按片段内微秒递增且不超界')
        if not all(math.isfinite(val) for val in (x,y)):
            raise ValueError('蒙版坐标必须为有限数')
        existing=t
    if positions:
        for i,(axis,length) in enumerate((('X',w),('Y',h)),1):
            points=[dict(id=O.new_id(),time_offset=row[0],left_control={'x':0.,'y':0.},
                         right_control={'x':0.,'y':0.},values=[2.0*row[i]/length]) for row in positions]
            keys.append(dict(id=O.new_id(),material_id=mid,property_type='KFTypeCommonMaskPosition'+axis,
                             keyframe_list=points))
            mask['config']['center'+axis]=points[-1]['values'][0]
    return keys


def set_effect_mask(d,seg,shape=None,width=None,height=None,x=None,y=None,rotation=None,
                    feather=None,positions=None,effect_id=None):
    """独立画面特效的矩形或圆形蒙版。位置为画布中心偏移像素，positions=[[段内微秒,x,y],...]，[] 清位置关键帧。"""
    from . import jy_effects as E
    s,cat,m=_fx(d,seg,effect_id)
    _unlocked(O.find_segment(d,s)[0])
    if m['id']!=s['material_id'] or cat!='video_effects':
        raise ValueError('只支持独立画面特效片段')
    old=m.get('effect_mask') or []
    if len(old)>1 or (old and old[0].get('name') not in ('矩形','圆形')):
        raise ValueError('仅支持单个矩形或圆形蒙版')
    if len(_ref_users(d,m['id']))>1 and old:
        raise ValueError('共享特效含现有蒙版，先拆分其引用')
    if old and (old[0].get('track_segment') or old[0].get('position_info')):
        raise ValueError('已跟踪的蒙版请在剪映修改')
    w,h=O.canvas_size(d)
    mask=deepcopy(old[0]) if old else {'id':O.new_id(),'constant_material_id':O.new_id(),
                                         'config':{'width':0.28,'height':0.5}}
    if shape or not old:
        mask.update(E.resource('effect_mask',shape or '矩形'))
    config=mask['config']
    if not all(math.isfinite(v) for v in (width,height,x,y,rotation,feather) if v is not None):
        raise ValueError('蒙版参数需要有限数值')
    if (width is not None and width<=0) or (height is not None and height<=0):
        raise ValueError('宽高必须为正')
    if feather is not None and not 0<=feather<=1:
        raise ValueError('羽化范围为 0 到 1')
    if x is not None or y is not None:
        active=any(k.get('material_id')==mask['constant_material_id'] and
                   k.get('property_type','').startswith('KFTypeCommonMaskPosition')
                   for k in s.get('common_keyframes') or [])
        if positions or (active and positions is None):
            raise ValueError('位置已由关键帧控制，请传 positions 替换或用 [] 清除')
    for key,value,factor in [('width',width,w),('height',height,h),('centerX',x,w/2),
                             ('centerY',y,h/2),('feather',feather,1),('rotation',rotation,1)]:
        if value is not None:
            config[key]=float(value)/factor
    if positions is not None:
        s['common_keyframes']=_mask_points(s,mask,positions,w,h)
    _isolate(d,s,cat,m)['effect_mask']=[mask]
    return s


def clear_effect_mask(d,seg,effect_id=None):
    """清除指定画面特效的所有蒙版及其关键帧。保留特效，作用范围将恢复到全画面。"""
    s,cat,m=_fx(d,seg,effect_id)
    _unlocked(O.find_segment(d,s)[0])
    mids={x['constant_material_id'] for x in (m.get('effect_mask') or [])}
    s['common_keyframes']=[k for k in s.get('common_keyframes') or [] if k.get('material_id') not in mids]
    _isolate(d,s,cat,m).pop('effect_mask',None)
    return s


def add_mosaic(d,start,duration,width,height,x=None,y=None,shape='矩形',strength=0.65,positions=None):
    """添加剪映原生局部马赛克，strength 0~1。可用 positions 给出手动位置关键帧。需要本机资源。"""
    s=add_video_effect(d,'马赛克',start,duration,{'effects_adjust_blur':strength})
    return set_effect_mask(d,s,shape=shape,width=width,height=height,x=x,y=y,positions=positions)


def retime_group(d,segments,speed=None,trim_in=0,trim_out=0,followers=None):
    """对齐的音视频片段一起裁剪及恒速变速。trim_in/out 是两端去掉的源微秒数，followers 是随尾点平移的明确片段列表。"""
    if not isinstance(segments,list) or not segments or (followers is not None and not isinstance(followers,list)):
        raise ValueError('请用列表显式指定关联片段')
    if any(type(t) is not int or t<0 for t in (trim_in,trim_out)):
        raise ValueError('裁剪量应为非负整数微秒')
    if speed is not None and (not math.isfinite(speed) or speed<=0):
        raise ValueError('倍速必须为有限正数')
    targets=[O.find_segment(d,key) for key in segments]
    following=[O.find_segment(d,key) for key in followers or []]
    if len({s['id'] for t,s in targets+following})!=len(targets+following):
        raise ValueError('选区内存在重复片段')
    anchor=targets[0][1]
    a=anchor['target_timerange']
    start=a.get('start',0)
    old=a['duration']
    updates={}
    lengths=[]
    for t,s in targets:
        _unlocked(t)
        r=s['target_timerange']
        if r.get('start',0)!=start or r['duration']!=old:
            raise ValueError('关联片段的起点和时长须一致')
        if O.segment_kind(d,s) not in ('audio','video') or s.get('reverse') or O.curve_points(d,s):
            raise ValueError('仅支持正放的恒速音视频')
        src=s.get('source_timerange') or {}
        n=src.get('duration',0)-trim_in-trim_out
        if n<=0:
            raise ValueError('裁剪后没有剩余素材')
        new=O._frames(d,n/(speed if speed is not None else O.get_speed(d,s)))
        lengths.append(new)
        updates[s['id']]=dict(r,duration=new)
    if len(set(lengths))!=1:
        raise ValueError('关联片段裁剪或变速后的时长不一致')
    delta=lengths[0]-old
    for t,s in following:
        _unlocked(t)
        r=s['target_timerange']
        updates[s['id']]=dict(r,start=r.get('start',0)+delta)
    for t in d['tracks']:
        if any(s['id'] in updates for s in t.get('segments',[])):
            _check_windows(t,updates)
    for t,s in targets:
        sp=O.get_ref(d,s,'speeds','speed')
        if sp:
            _isolate(d,s,'speeds',sp)
        if trim_in or trim_out:
            src=s['source_timerange']
            O.trim_source(d,s,src_start=src.get('start',0)+trim_in,
                          src_dur=src['duration']-trim_in-trim_out,ripple=False)
        if speed is not None:
            O.set_speed(d,s,speed,ripple=False)
        if s['target_timerange']['duration']!=lengths[0]:
            raise ValueError('成组时长发生偏差')
    for t,s in following:
        s['target_timerange']=updates[s['id']]
        t['segments'].sort(key=lambda a:a['target_timerange'].get('start',0))
    O.recalc_duration(d)
    return dict(previous=old,duration=lengths[0],delta=delta,segments=[s['id'] for _,s in targets],
                shifted=[s['id'] for _,s in following])


def get_audio_params(d,seg):
    """返回原始音量、dB、音轨静音、淡入淡出、原生音效及其参数。"""
    t,s=O.find_segment(d,seg)
    if O.segment_kind(d,s) not in ('audio','video'):
        raise ValueError('需要音频或视频片段')
    fx=[dict(effect_id=m['id'],name=m.get('name'),params=deepcopy(m.get('audio_adjust_params',[])))
        for _,m in O.ref_materials(d,s,'audio_effects')]
    fade=O.get_ref(d,s,'audio_fades') or {}
    return dict(volume=s.get('volume',1),db=O.get_volume_db(s),muted=O.track_state(d,t)['mute'],
                fade_in=fade.get('fade_in_duration',0),fade_out=fade.get('fade_out_duration',0),effects=fx)


def set_audio_effect_params(d,seg,params,effect_id=None):
    """更新已挂载音效的指定参数，保留其他项。有多个音效时传 effect_id。"""
    t,s=O.find_segment(d,seg)
    _unlocked(t)
    hits=[m for _,m in O.ref_materials(d,s,'audio_effects') if not effect_id or m['id']==effect_id]
    if len(hits)!=1:
        raise ValueError('需要唯一音效，可用 effect_id 指定')
    m=hits[0]
    changed=deepcopy(m.get('audio_adjust_params') or [])
    _effect_values({'adjust_params':changed},params)
    _isolate(d,s,'audio_effects',m)['audio_adjust_params']=changed
    return s
