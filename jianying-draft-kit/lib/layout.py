"""画布、裁剪、对齐、属性复用和踩点。"""
from copy import deepcopy
import math,re
from . import native as N, jy_ops as O
from .captions import _copy_style,_copy_refs,_drop

def _video(d,seg):
    t,s=O.find_segment(d,seg)
    N._unlocked(t)
    cat,m=O.mat_index(d)[s['material_id']]
    if cat!='videos':
        raise ValueError('请选择视频或图片')
    return s,m

def set_canvas_background(d,seg,color=None,blur=None):
    """画面背景填充。color 为 #RRGGBB 或 #RRGGBBAA，blur 为 1–4 档，都省略时清空。"""
    s,_=_video(d,seg)
    body=dict(type='canvas_color',color='')
    if color is not None:
        if blur is not None or not re.fullmatch('#[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?',color):
            raise ValueError('颜色与模糊二选一，请传十六进制色值')
        body['color']=color.lower()+('ff' if len(color)==7 else '')
    elif blur is not None:
        if type(blur)!=int or not 1<=blur<=4:
            raise ValueError('模糊档位范围 1–4')
        body=dict(type='canvas_blur',blur=(.0625,.375,.75,1.)[blur-1])
    m=O._one(d,s,'canvases',None,lambda:dict(id=O.new_id()))
    body['id']=m['id']
    m.clear()
    m.update(body)
    return s

def set_crop(d,seg,left=0,top=0,right=1,bottom=1):
    """矩形裁剪。传入相对原素材的保留区域，左上角为 0,0，右下角为 1,1。省略恢复完整画面。"""
    if not (0<=left<right<=1 and 0<=top<bottom<=1):
        raise ValueError('裁剪边界无效')
    s,src=_video(d,seg)
    m=N._isolate(d,s,'videos',src)
    crop={}
    for row,y in [('upper',top),('lower',bottom)]:
        for col,x in [('left',left),('right',right)]:
            crop[row+'_'+col+'_x']=x
            crop[row+'_'+col+'_y']=y
    m.update(crop=crop,crop_ratio='free',crop_scale=1.,crop_angle=0.)
    return s

def align_clip(d,seg,horizontal=None,vertical=None,margin=0):
    """将静态视频或图片与画布对齐。水平 left/center/right，垂直 top/center/bottom，边距为像素。"""
    s,m=_video(d,seg)
    if horizontal is None and vertical is None or margin<0:
        raise ValueError('请指定对齐方向以及非负边距')
    for p in ('rotation','scale_x','scale_y'):
        O._no_kf(d,s,p,False)
    if m.get('crop_angle') or s.get('keyframe_refs'):
        raise ValueError('无法确定旋转裁剪或外部关键帧下的边界')
    rect=m.get('crop') or {}
    a,b=rect.get('upper_left_x',0),rect.get('upper_left_y',0)
    e,f=rect.get('lower_right_x',1),rect.get('lower_right_y',1)
    if (rect.get('lower_left_x',0),rect.get('lower_left_y',1),rect.get('upper_right_x',1),rect.get('upper_right_y',0))!=(a,f,e,b):
        raise ValueError('仅支持矩形裁剪')
    w,h=m['width']*(e-a),m['height']*(f-b)
    cw,ch=O.canvas_size(d)
    if min(w,h,cw,ch)<=0:
        raise ValueError('画面尺寸异常')
    fit=min(cw/w,ch/h)
    c=s.get('clip') or {}
    scale=c.get('scale') or {}
    w,h=w*fit*abs(scale.get('x',1)),h*fit*abs(scale.get('y',1))
    rad=math.radians(c.get('rotation',0))
    cs,sn=abs(math.cos(rad)),abs(math.sin(rad))
    dx=(cw-w*cs-h*sn)/2-margin
    dy=(ch-w*sn-h*cs)/2-margin
    O.set_position(d,s,{None:None,'left':-dx,'center':0,'right':dx}[horizontal],
                   {None:None,'top':dy,'center':0,'bottom':-dy}[vertical])
    return s

def _motion(d,src,dst):
    if src.get('keyframe_refs') or dst.get('keyframe_refs'):
        raise ValueError('外部关键帧请在剪映内复制')
    props=set(O.KF_TYPES.values())
    keep=[k for k in dst.get('common_keyframes') or [] if k['property_type'] not in props]
    for k in src.get('common_keyframes') or []:
        if k['property_type'] not in props:
            continue
        if k.get('material_id') or any(p.get('graphID') or p.get('graph_id') for p in k.get('keyframe_list',[])):
            raise ValueError('不复制依赖其他素材或自定义曲线的关键帧')
        k=deepcopy(k)
        k['id']=O.new_id()
        prev=-1
        for p in k['keyframe_list']:
            p['id']=O.new_id()
            pos=O.to_timeline_time(d,src,p.get('time_offset',0))-src['target_timerange'].get('start',0)
            if not 0<=pos<=O._seg_dur(src):
                raise ValueError('源关键帧在片段外')
            offset=round(pos/O._seg_dur(src)*O._seg_dur(dst))
            tm=O.to_source_time(d,dst,dst['target_timerange'].get('start',0)+offset)
            if tm<=prev:
                raise ValueError('时长压缩后关键帧冲突')
            prev=p['time_offset']=tm
        keep.append(k)
    dst['common_keyframes']=keep

def copy_attributes(d,seg,targets,attributes):
    """选择性复制 transform/motion/opacity/crop/canvas/mask/blend/text_style/animation/volume/fade。保持目标取材与时长。"""
    src=O._seg(d,seg)
    if not isinstance(targets,list) or not targets or not isinstance(attributes,list) or not attributes:
        raise ValueError('targets 和 attributes 需要非空数组')
    attrs=set(attributes)
    visual={'video','photo','text','sticker'}
    pairs={'canvas':('canvases',None),'mask':('common_mask','mask'),'blend':('effects','mix_mode'),
           'animation':('material_animations',None),'fade':('audio_fades',None)}
    unknown=attrs-{'transform','motion','opacity','crop','text_style','volume'}-pairs.keys()
    if unknown:
        raise ValueError('未知属性 '+str(unknown))
    if 'motion' in attrs:
        attrs.update(['transform','opacity'])
    out=[]
    seen={src['id']}
    for target in targets:
        if not isinstance(target,str):
            raise ValueError('请使用目标片段 ID')
        track,dst=O.find_segment(d,target)
        N._unlocked(track)
        if dst['id'] in seen:
            raise ValueError('源与目标片段重复')
        seen.add(dst['id'])
        a,b=O.segment_kind(d,src),O.segment_kind(d,dst)
        kinds={a,b}
        if attrs & {'crop','mask','canvas','blend'} and not kinds<= {'video','photo'}:
            raise ValueError('需要视频或图片')
        if attrs & {'transform','motion','opacity','animation'} and not kinds<=visual:
            raise ValueError('需要画面片段')
        if attrs & {'volume','fade'} and not kinds<= {'audio','video'}:
            raise ValueError('需要视频或音频')
        if 'animation' in attrs and a!=b and not kinds<={'video','photo'}:
            raise ValueError('动画的源与目标类型不兼容')
        if 'text_style' in attrs:
            _copy_style(d,src,dst)
        if 'motion' in attrs:
            _motion(d,src,dst)
        for typ,props,fields in [('transform',('x','y','rotation','scale_x','scale_y'),('transform','scale','flip','rotation')),
                                 ('opacity',('alpha',),('alpha',))]:
            if typ not in attrs:
                continue
            if 'motion' not in attrs:
                for obj in (src,dst):
                    for prop in props:
                        O._no_kf(d,obj,prop,False)
            for field in fields:
                _transfer(src.get('clip') or {},dst.setdefault('clip',{}),field)
            if typ=='transform':
                _transfer(src,dst,'uniform_scale')
        if 'volume' in attrs:
            for field in ('volume','last_nonzero_volume'):
                _transfer(src,dst,field)
        if 'crop' in attrs:
            idx=O.mat_index(d)
            sm=idx[src['material_id']][1]
            dm=N._isolate(d,dst,'videos',idx[dst['material_id']][1])
            for key in ('crop','crop_angle','crop_ratio','crop_scale'):
                _transfer(sm,dm,key)
        for label,(cat,typ) in pairs.items():
            if label not in attrs:
                continue
            if label=='animation':
                need=sum(int(x.get('duration',0)) for x in O._anims(d,src) if x.get('type') in ('in','out'))
                if need>O._seg_dur(dst):
                    raise ValueError('目标比动画短')
            if label=='fade':
                f=O.get_ref(d,src,'audio_fades') or {}
                if f.get('fade_in_duration',0)+f.get('fade_out_duration',0)>O._seg_dur(dst):
                    raise ValueError('目标比淡入淡出短')
            _drop(d,dst,cat,typ)
            _copy_refs(d,src,dst,cat,typ)
            if label=='animation':
                O._fix_anim(d,dst)
        out.append(dst)
    return out

def _transfer(src,dst,key):
    if key in src:
        dst[key]=deepcopy(src[key])
    else:
        dst.pop(key,None)

def get_beats(d,seg):
    """查询手动节拍的源时间及时间线时间。"""
    s=O._seg(d,seg)
    beats=O.get_ref(d,s,'beats') or {}
    return [dict(source=t,timeline=O.to_timeline_time(d,s,t)) for t in beats.get('user_beats') or []]

def set_beats(d,seg,times,time_base='timeline',mode='replace'):
    """写入手动踩点与相应音频标记。times 为微秒数组，mode 为 replace/add/remove。"""
    t,s=O.find_segment(d,seg)
    N._unlocked(t)
    if O.segment_kind(d,s)!='audio' or mode not in ('replace','add','remove') or time_base not in ('timeline','source'):
        raise ValueError('音频片段、操作模式或时间基准不正确')
    if not isinstance(times,list) or not all(type(v)==int for v in times):
        raise ValueError('times 需要整数数组')
    r=s['target_timerange' if time_base=='timeline' else 'source_timerange']
    start=r.get('start',0)
    if any(not start<=v<start+r['duration'] for v in times):
        raise ValueError('踩点超出片段')
    values={O.to_source_time(d,s,v) if time_base=='timeline' else v for v in times}
    b=O._one(d,s,'beats',None,lambda:dict(id=O.new_id(),type='beats',ai_beats={'melody_percents':[.6]}))
    old=set(b.get('user_beats') or [])
    new={'add':old|values,'remove':old-values,'replace':values}[mode]
    b['user_beats']=sorted(new)
    marks=N._isolate(d,s,'time_marks',O._marks_mat(d,s,True))
    items=marks.get('mark_items') or []
    items=[p for p in items if not ((p.get('time_range') or {}).get('start',0) in old-new
           and p.get('color','').lower()=='#00c1cd' and re.fullmatch(r'标记 \d+',p.get('title','')))]
    existing={(p.get('time_range') or {}).get('start',0) for p in items}
    for v in sorted(new-existing):
        items.append(dict(id=O.new_id(),time_range=dict(start=v),title='标记 %02d'%(len(items)+1),color='#00c1cd'))
    marks['mark_items']=sorted(items,key=lambda p:p['time_range'].get('start',0))
    return get_beats(d,s)
