"""可编辑标题、花字和 SRT。使用剪映面板单位，时间统一为微秒。"""
import re, math, json
from pathlib import Path
from copy import deepcopy
from . import jy_ops as O, native as N
from .assets import _pick

def _mat(d,s):
    cat,m=O.mat_index(d)[s['material_id']]
    if cat!='texts':
        raise ValueError('目标需要是原生文字或字幕')
    return m

def _writable(d,seg):
    t,s=O.find_segment(d,seg)
    N._unlocked(t)
    return s,N._isolate(d,s,'texts',_mat(d,s))

def _num(x,lo=0,hi=100):
    if not isinstance(x,(float,int)) or not lo<=x<=hi:
        raise ValueError(f'数值须在 {lo} 到 {hi} 内')
    return x

def _solid(color):
    if not re.fullmatch('#[0-9a-fA-F]{6}',color):
        raise ValueError('颜色须为 #RRGGBB')
    return dict(render_type='solid',solid=dict(color=[int(color[i:i+2],16)/255 for i in (1,3,5)]))

def _opts(opt,**defaults):
    if opt is True:
        opt={}
    if isinstance(opt,str):
        opt={'color':opt}
    if not isinstance(opt,dict) or set(opt)-defaults.keys():
        raise ValueError('可选参数为 '+', '.join(defaults))
    return {**defaults,**opt}

def _flag(m,bit,on):
    flags=m.get('check_flag',7)
    m['check_flag']=flags|bit if on else flags&~bit

def _style(m,inner,*,bold=None,italic=None,underline=None,align=None,letter=None,line=None,
           stroke=None,shadow=None,background=None):
    styles=inner.get('styles')
    if not styles:
        raise ValueError('缺少文字样式')
    if align is not None:
        m['alignment']={'left':0,'center':1,'right':2}[align]
    if letter is not None:
        m['letter_spacing']=_num(letter,-100,100)*.05
    if line is not None:
        m['line_spacing']=_num(line,-100,100)*.05
    for k,val,attr,n in [('bold',bold,'bold_width',.008),('italic',italic,'italic_degree',10),
                         ('underline',underline,'underline',True)]:
        if val is not None:
            if not isinstance(val,bool):
                raise ValueError(k+' 需要布尔值')
            for st in styles:
                st[k]=val
            m[attr]=n if val else (False if attr=='underline' else 0)
    for bit,opt in [(8,stroke),(16,background),(32,shadow)]:
        if opt is not None:
            _flag(m,bit,opt is not False)
    if stroke is not None:
        items=[]
        m.update(border_color='',border_width=0,border_alpha=1.)
        if stroke is not False:
            p=_opts(stroke,color='#000000',width=40,opacity=100)
            w=_num(p['width'])/500
            alpha=_num(p['opacity'])/100
            items=[dict(content=_solid(p['color']),width=w,mode=0,alpha=alpha)]
            m.update(border_color=p['color'],border_width=w,border_alpha=alpha)
        for st in styles:
            st['strokes']=deepcopy(items)
    if shadow is not None:
        items=[]
        m['has_shadow']=shadow is not False
        if shadow is not False:
            p=_opts(shadow,color='#000000',distance=5,angle=-45,blur=15,opacity=90)
            a=_num(p['angle'],-180,180)
            alpha=_num(p['opacity'])/100
            dist=_num(p['distance'])
            blur=_num(p['blur'])/100
            items=[dict(content=_solid(p['color']),angle=a,alpha=alpha,distance=dist,diffuse=blur/6,
                        thickness_projection_enable=False,thickness_projection_angle=a,thickness_projection_distance=0)]
            rad=math.radians(a)
            m.update(shadow_angle=a,shadow_color=p['color'],shadow_alpha=alpha,shadow_smoothing=blur*3,
                     shadow_distance=dist,shadow_point=dict(x=alpha*math.cos(rad),y=alpha*math.sin(rad)))
        for st in styles:
            st['shadows']=deepcopy(items)
    if background is not None:
        m.update(background_style=0,background_color='')
        if background is not False:
            p=_opts(background,color='#000000',opacity=100,radius=0,width=14,height=14,x=50,y=50,style=1)
            _solid(p['color'])
            m.update(background_style=_num(p['style'],1,2),background_color=p['color'],
                     background_alpha=_num(p['opacity'])/100,background_round_radius=_num(p['radius'])/100,
                     background_width=_num(p['width'])/100,background_height=_num(p['height'])/100,
                     background_horizontal_offset=_num(p['x'])/50-1,background_vertical_offset=_num(p['y'])/50-1)
    m.update(content=json.dumps(inner,ensure_ascii=False))

def set_text_style(d,seg,bold=None,italic=None,underline=None,align=None,letter=None,line=None,
                   stroke=None,shadow=None,background=None,size=None,color=None,font=None):
    """修改文字样式。描边、阴影、背景可传参数对象、色值或 false 关闭。font 取本机字体文件名或缓存 ID。"""
    if font is not None or size is not None or color is not None:
        choice=_pick('font',font) if font is not None else {}
        N.set_text(d,seg,size=size,color=color,font_path=choice.get('path'),font_id=choice.get('resource_id'),font_name=choice.get('name'))
    s,m=_writable(d,seg)
    _style(m,N._content(m),bold=bold,italic=italic,underline=underline,align=align,letter=letter,line=line,
           stroke=stroke,shadow=shadow,background=background)
    return s

def _drop(d,s,cat,typ=None):
    for _,m in O.ref_materials(d,s,cat,typ):
        if m['id'] in s['extra_material_refs']:
            O._detach(d,s,m)

def _effect(d,s,kind,hit):
    _drop(d,s,'effects',kind)
    if not hit:
        return
    rid=hit['resource_id']
    effect=dict(id=O.new_id(),type=kind,source_platform=1,sub_type='none',resource_id=rid,
                effect_id=rid,path=hit['path'],name=hit['name'])
    O._attach(d,s,'effects',effect)
    if kind=='text_effect':
        effect['category_name']='my_default'
        s['extra_material_refs'].append(effect['id'])
    return effect

def set_text_effect(d,seg,name=None):
    """使用剪映本地花字。省略 name 时清除花字，保留文案。"""
    hit=_pick('text_effect',name) if name is not None else None
    s,m=_writable(d,seg)
    inner=N._content(m)
    if not inner.get('styles'):
        raise ValueError('文字缺少可应用的样式')
    for st in inner['styles']:
        if hit:
            st['effectStyle']=dict(id=hit['resource_id'],path=hit['path'])
        else:
            st.pop('effectStyle',None)
    _effect(d,s,'text_effect',hit)
    m.update(content=json.dumps(inner,ensure_ascii=False),use_effect_default_color=bool(hit))
    return s

def set_text_glow(d,seg,color='#ffffff',strength=30,radius=20,enabled=True):
    """设置剪映外发光，强度和范围使用 0–100，enabled=false 清除。"""
    s,text=_writable(d,seg)
    _flag(text,64,enabled)
    if not enabled:
        _drop(d,s,'effects','bloom')
        return s
    _solid(color)
    m=_effect(d,s,'bloom',_pick('bloom','外发光'))
    m.update(panel_id='tool_text_glow',bloom_params=dict(color=color,strength=_num(strength)/100,
             range=_num(radius)/100,dir_x=.5,dir_y=.5))
    return s

def _copy_style(d,src,dst):
    a=_mat(d,src)
    s,b=_writable(d,dst)
    first,second=N._content(a),N._content(b)
    styles=deepcopy(first['styles'])
    if not styles:
        raise ValueError('源文字缺少可复制样式')
    if len(styles)==1:
        styles[0]['range']=[0,N._utf16(second['text'])]
    elif first['text']!=second['text']:
        raise ValueError('多样式模板仅支持文案完全相同的目标，避免错位')
    for k in set(a)|set(b):
        if k.startswith(('font_','border_','background_','shadow_')) or k in (
            'bold_width','italic_degree','underline','alignment','letter_spacing','line_spacing',
            'typesetting','text_color','text_size','has_shadow','global_alpha','use_effect_default_color'):
            if k in a:
                b[k]=deepcopy(a[k])
            else:
                b.pop(k,None)
    b['check_flag']=(b.get('check_flag',7)&~120)|(a.get('check_flag',7)&120)
    second['styles']=styles
    b['content']=json.dumps(second,ensure_ascii=False)
    for typ in ('text_effect','bloom'):
        _drop(d,s,'effects',typ)
        _copy_refs(d,src,dst,'effects',typ)

def _copy_refs(d,src,dst,cat,typ=None):
    ids={}
    for c,m in O.ref_materials(d,src,cat,typ):
        if m['id'] in ids:
            dst['extra_material_refs'].append(ids[m['id']])
            continue
        clone=deepcopy(m)
        clone['id']=O.new_id()
        if clone.get('constant_material_id'):
            clone['constant_material_id']=O.new_id()
        ids[m['id']]=clone['id']
        O._attach(d,dst,c,clone)

def _stamp(raw):
    match=re.fullmatch(r'(\d+):([0-5]\d):([0-5]\d)[,.](\d{3})',raw.strip())
    if not match:
        raise ValueError('字幕时间格式无效 '+raw[:50])
    h,m,s,ms=map(int,match.groups())
    return (((h*60+m)*60+s)*1000+ms)*1000

def _cues(body,offset):
    text=body.lstrip('\ufeff').replace('\r\n','\n').replace('\r','\n').strip()
    for i,block in enumerate(re.split(r'\n[ \t]*\n+',text),1):
        lines=block.split('\n')
        if lines[0].strip().isdigit():
            lines.pop(0)
        if len(lines)<2 or lines[0].count('-->')!=1:
            raise ValueError(f'第 {i} 条 SRT 不完整')
        a,b=(_stamp(x)+offset for x in lines.pop(0).split('-->'))
        if a<0 or a>=b or not ''.join(lines).strip():
            raise ValueError(f'第 {i} 条字幕时间或内容无效')
        yield a,b,'\n'.join(lines)

def import_srt(d,path=None,content=None,track=None,offset=0,style=None,template=None,x=0,y=None):
    """将 SRT 文本或本地文件导入可编辑字幕轨。时间偏移为微秒，template 可指定同工程文字片段。"""
    if (path is None)==(content is None):
        raise ValueError('只选 path 或 content 一种输入')
    if path is not None:
        raw=Path(path).read_bytes()
        content=raw.decode('utf-16' if raw.startswith((b'\xff\xfe',b'\xfe\xff')) else 'utf-8-sig')
    cues=sorted(_cues(content,int(offset)))
    if any(cur[0]<prev[1] for prev,cur in zip(cues,cues[1:])):
        raise ValueError('字幕重叠，请分轨导入')
    src=O._seg(d,template) if template else None
    t=N.add_track(d,'text','字幕') if track is None else O._track(d,track)
    N._unlocked(t)
    if t['type'] not in ('mixed','text'):
        raise ValueError('字幕需要文字轨或混排轨')
    y=-round(O.canvas_size(d)[1]*.36) if y is None else y
    # 批量构建，不为每一行重扫整个工程。
    base={'tracks':[],'materials':{},'canvas_config':d.get('canvas_config',{})}
    sample=N.add_text(base,'字',0,1000000,x=x,y=y)
    if src:
        temp=deepcopy(base['tracks'][0])
        temp['segments']=[src]
        base['tracks'].append(temp)
        for key,(cat,m) in O.mat_index(d).items():
            if key==src['material_id'] or key in (src.get('extra_material_refs') or []):
                base['materials'].setdefault(cat,[]).append(deepcopy(m))
        _copy_style(base,src,sample)
    if style:
        set_text_style(base,sample,**style)
    mat=_mat(base,sample)
    inner=N._content(mat)
    if len(inner.get('styles',[]))!=1:
        raise ValueError('字幕模板需要单一样式')
    rows=[]
    for a,b,txt in cues:
        s=deepcopy(sample)
        m=deepcopy(mat)
        inner['text']=txt
        inner['styles'][0]['range']=[0,N._utf16(txt)]
        m.update(id=O.new_id(),name=txt,type='subtitle',add_type=1,content=json.dumps(inner,ensure_ascii=False))
        s.update(id=O.new_id(),material_id=m['id'],target_timerange=dict(start=a,duration=b-a),extra_material_refs=[])
        refs={}
        for cat,r in O.ref_materials(base,sample):
            if r['id'] not in refs:
                clone=deepcopy(r)
                clone['id']=refs[r['id']]=O.new_id()
                d['materials'].setdefault(cat,[]).append(clone)
            s['extra_material_refs'].append(refs[r['id']])
        rows.append(s)
        d['materials'].setdefault('texts',[]).append(m)
    N._check_windows(t,{s['id']:s['target_timerange'] for s in rows},rows)
    t['segments']=sorted(t.get('segments',[])+rows,key=lambda x:x['target_timerange'].get('start',0))
    O.recalc_duration(d)
    return rows

def get_srt(d,track=None,include_titles=False):
    """返回 SRT 文本，不写文件。默认筛选字幕，不含普通标题。"""
    def fmt(v):
        secs,ms=divmod((v+500)//1000,1000)
        mins,s=divmod(secs,60)
        h,m=divmod(mins,60)
        return f'{h:02}:{m:02}:{s:02},{ms:03}'
    idx=O.mat_index(d)
    cues=[]
    for t in [O._track(d,track)] if track is not None else d['tracks']:
        for s in t.get('segments',[]):
            cat,m=idx.get(s.get('material_id'),('',{}))
            if cat=='texts' and (include_titles or m.get('type')=='subtitle'):
                r=s['target_timerange']
                a=r.get('start',0)
                cues.append((a,a+r['duration'],N._content(m)['text']))
    return ''.join(f'{i}\n{fmt(a)} --> {fmt(b)}\n{txt}\n\n' for i,(a,b,txt) in enumerate(sorted(cues),1))

def highlight_text(d,seg,keyword,color=None,size=None,bold=None,occurrence=None):
    """按字面关键词为原生标题或字幕局部着色、缩放或加粗。occurrence 从 1 起，省略则修改全部命中。"""
    if not isinstance(keyword,str) or not keyword or all(x is None for x in (color,size,bold)):
        raise ValueError('需提供关键词和至少一个样式')
    if size is not None and (not math.isfinite(size) or size<=0):
        raise ValueError('字号须为正数')
    if bold is not None and not isinstance(bold,bool):
        raise ValueError('bold 需要布尔值')
    s,m=_writable(d,seg)
    inner=N._content(m)
    txt=inner['text']
    matches=list(re.finditer(re.escape(keyword),txt))
    if not matches or occurrence is not None and (type(occurrence)!=int or not 1<=occurrence<=len(matches)):
        raise ValueError('未找到指定关键词或次数')
    if occurrence is not None:
        matches=[matches[occurrence-1]]
    intervals=[(N._utf16(txt[:match.start()]),N._utf16(txt[:match.end()])) for match in matches]
    result=[]
    cursor=0
    for style in inner.get('styles',[]):
        a,b=style['range']
        if a!=cursor or b<=a:
            raise ValueError('不支持重叠或有间隙的样式区间')
        cursor=b
        bounds=sorted({a,b}|{k for pair in intervals for k in pair if a<k<b})
        for x,y in zip(bounds,bounds[1:]):
            st=deepcopy(style)
            st['range']=[x,y]
            if any(l<=x<r for l,r in intervals):
                if color is not None:
                    st['fill']=dict(content=_solid(color))
                if size is not None:
                    st['size']=size
                if bold is not None:
                    st['bold']=bold
            result.append(st)
    if cursor!=N._utf16(txt):
        raise ValueError('样式范围与 UTF-16 文本长度不一致')
    inner['styles']=result
    m['content']=json.dumps(inner,ensure_ascii=False)
    return s
