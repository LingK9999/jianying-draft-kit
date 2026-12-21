"""Read-only offscreen draft preview via the local Jianying video editor runtime.

Windows 用剪映安装目录里的 bun.exe + videoeditor_addon.node；macOS 用官网版 .app/Contents/Frameworks 下的
bun + videoeditor_addon.node（Mac App Store 版不带这两个文件，preview 会明确报错）。"""
from __future__ import annotations
import json
import math
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import time
import uuid
import zlib
from . import jy_effects as E, jy_ops as O
from .draft_io import Draft, Conflict, _stat
from .batch import _snapshot, _check

_PLACEHOLDER=re.compile(r'##_draftpath_placeholder_[A-Za-z0-9_-]+_##[/\\](.+)')
_MAX_FRAMES=24

def _unchanged(dr):
    if any(_stat(p)!=stamp for p,stamp in dr._stamps.items()):
        raise Conflict('预览期间草稿已更改，请重新读取当前版本')

def _frame_times(times,duration,fps):
    if not 0<fps<=1000 or duration<=0:
        raise ValueError('需要非空时间线和有效帧率')
    if isinstance(times,int):
        times=[times]
    if not isinstance(times,(list,tuple)) or not 1<=len(times)<=_MAX_FRAMES:
        raise ValueError(f'一次可请求 1–{_MAX_FRAMES} 个时间点')
    output=[]
    for t in times:
        if type(t)!=int or not 0<=t<duration:
            raise ValueError('取帧时间需要为时间线范围内的整数微秒，不能取结束点')
        # The native SDK may round up to the end of the timeline. Seek to
        # the start of the frame containing the requested time.
        i=math.floor((t+.5)*fps/O.US)
        output.append(round(i*O.US/fps))
    return output

def _geometry(d,max_edge):
    w,h=O.canvas_size(d)
    if min(w,h)<2 or max(w,h)>16384 or type(max_edge)!=int or not 64<=max_edge<=1920:
        raise ValueError('画布尺寸或预览长边不合法，长边可选 64–1920')
    ratio=min(1.,max_edge/max(w,h),1080/min(w,h))
    width,height=[round(val*ratio) for val in (w,h)]
    if min(width,height)<2 or abs(width/height-w/h)>.015:
        raise ValueError('预览尺寸过小，无法维持画布比例')
    return width,height

def _resolve(raw,root):
    if raw.startswith('##_draftpath_placeholder_'):
        m=_PLACEHOLDER.fullmatch(raw)
        if not m:
            raise ValueError('草稿包含无法解析的相对资源占位符')
        f=(root/m[1]).resolve()
        if not f.is_relative_to(root):
            raise ValueError('相对资源路径超出草稿目录')
        return f.as_posix()
    return raw

def _rid(obj):
    # 资源目录按 id 找：素材用 resource_id/effect_id，字体用 font_id 或数字 id
    rid=obj.get('resource_id') or obj.get('effect_id') or obj.get('font_id') or ''
    if not rid and isinstance(obj.get('id'),str) and obj['id'].isdecimal():
        rid=obj['id']
    return str(rid or '')

def _paths(obj,root):
    # Keep all rewrites in the disposable copy. The service must never
    # receive the original draft as its writable working directory.
    # 工程是从别的机器（如 Windows）拷来时，资源路径先换算到这台机器的安装目录/缓存/字体目录。
    if isinstance(obj,dict):
        rid=_rid(obj)
        for key,val in obj.items():
            if isinstance(val,str) and ('path' in key.lower() or key in ('image','file')):
                val=_resolve(val,root)
                if not val.startswith('##_draftpath_placeholder_'):
                    obj[key]=E.resolve_path_for_machine(val,rid)[0]
            elif isinstance(val,(list,dict)):
                _paths(val,root)
    elif isinstance(obj,list):
        for item in obj:
            _paths(item,root)

def _prepare(d,root,times):
    issues=[]
    checked={}
    def verify(p,kind,mid,media=False):
        if not p:
            return
        k=(p,media)
        if k not in checked:
            f=Path(p)
            try:
                if not f.is_absolute() or '://' in p:
                    checked[k]='unresolved'
                elif (f.is_file() if media else f.exists()):
                    checked[k]=None
                else:
                    checked[k]='missing'
            except (ValueError,OSError):
                checked[k]='inaccessible'
        if checked[k]:
            issues.append(dict(category=kind,material=mid,path=p,status=checked[k]))
    def visit(data,points=None):
        data['path']=''
        idx=O.mat_index(data)
        used=set()
        nested=set()
        for t in data['tracks']:
            previous_tail=0
            for s in t.get('segments') or []:
                refs=s.get('extra_material_refs') or []
                r=s.get('target_timerange') or {}
                start=r.get('start',0)
                tail=sum(int(idx[i][1].get('duration') or 0) for i in refs
                         if i in idx and idx[i][0]=='transitions')
                lo=start-previous_tail
                previous_tail=tail
                if points is not None and not any(lo<=p<start+r.get('duration',0)+tail for p in points):
                    continue
                used.update([s.get('material_id'),*refs])
                if any(idx.get(i,('',))[0]=='drafts' for i in refs):
                    nested.add(s.get('material_id'))
        for mid in sorted(used,key=str):
            if mid not in idx:
                issues.append(dict(status='missing_ref',material=mid))
                continue
            kind,m=idx[mid]
            if kind=='drafts':
                child=m.get('draft')
                if isinstance(child,dict) and 'tracks' in child:
                    visit(child)
                else:
                    issues.append(dict(category=kind,material=mid,status='external_compound'))
            elif kind in ('videos','photos','audios') and mid not in nested:
                if m.get('path'):
                    verify(m['path'],kind,mid,True)
                else:
                    issues.append(dict(category=kind,material=mid,status='source_not_local'))
                verify(m.get('reverse_path'),'reverse',mid,True)
            elif kind=='texts':
                verify(m.get('font_path'),'font',mid,True)
                raw=m.get('content')
                try:
                    inner=json.loads(raw) if isinstance(raw,str) else raw
                except ValueError:
                    inner=None
                if isinstance(inner,dict):
                    for st in inner.get('styles') or []:
                        for key in ('font','effectStyle'):
                            obj=st.get(key)
                            if isinstance(obj,dict) and obj.get('path'):
                                obj['path']=_resolve(obj['path'],root)
                                verify(obj['path'],key,mid,key=='font')
                    if isinstance(raw,str):
                        m['content']=json.dumps(inner,ensure_ascii=False)
            else:
                verify(m.get('path'),kind,mid)
                for a in m.get('animations') or []:
                    verify(a.get('path'),'animation',mid)
    _paths(d,root)
    # The native renderer receives the entire timeline. Only preflight the
    # relevant media, including transition neighbors and active child drafts.
    visit(d,times)
    return issues

def _engine(work,spec,timeout):
    worker=Path(__file__).with_name('preview_worker.cjs').resolve()
    if sys.platform=='darwin':
        base=E.mac_renderer_dir()
        if base is None:
            raise RuntimeError('本机剪映 Mac 版没有后台渲染组件（Mac App Store 版不带 bun / videoeditor_addon.node）。'
                               '请安装剪映官网版 VideoFusion-macOS.app，或用 JIANYING_INSTALL 指向其 Contents 目录。未启动编辑器')
        install=base.resolve()
        bun=install/'Frameworks'/'bun'
        addon=install/'Frameworks'/'videoeditor_addon.node'
        # Mac 的 bun 在 Contents/Frameworks，模型目录在 .app/Contents/Resources/models，由 request.json 告诉 worker
        spec=dict(spec,modelsDir=str(install/'Resources'/'models'))
    else:
        install=E.install_dir().resolve()
        bun=install/'bun.exe'
        addon=install/'videoeditor_addon.node'
    if not addon.is_file() or not bun.is_file() or not worker.is_file():
        raise RuntimeError('本机缺少兼容的剪映后台渲染组件（%s），未启动编辑器'%addon)
    (work/'request.json').write_text(json.dumps(spec),encoding='utf-8')
    result=work/'report.json'
    # No dependencies on the interactive desktop. SDK logs are intentionally
    # not returned, since they can include source paths and unrelated metadata.
    env=dict(os.environ)
    for key in ('BUN_OPTIONS','NODE_OPTIONS','BUN_INSPECT','BUN_CONFIG_VERBOSE_FETCH'):
        env.pop(key,None)
    if os.name=='nt':
        options=dict(creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS)
    else:
        def _background():  # 低优先级、独立会话，不随父进程的终端信号退出
            try:
                os.nice(5)
            except OSError:
                pass
        options=dict(start_new_session=True,preexec_fn=_background)
    start=time.monotonic()
    proc=subprocess.Popen([str(bun),str(worker)],cwd=work,stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=env,**options)
    try:
        while not result.is_file():
            if proc.poll() is not None:
                if result.is_file():
                    break
                raise RuntimeError(f'剪映后台组件提前退出 ({proc.returncode})，未返回合成帧')
            if time.monotonic()-start>timeout:
                raise TimeoutError('后台合成超时，已取消本次取帧')
            time.sleep(.025)
        report=json.loads(result.read_text('utf8'))
        if report.get('error'):
            raise RuntimeError('剪映后台取帧失败 '+report['error'])
        return report,install.parent.name+' '+install.name
    finally:
        # Native DLLs in some builds keep a thread alive after shutdown.
        # This handle always belongs to our private, single-use child.
        try:
            proc.wait(timeout=.15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)

def _write_png(path,rgba,width,height):
    """RGBA 原始像素 → PNG。有 Pillow 用 Pillow；没有就用 zlib 手写（无依赖）。"""
    try:
        from PIL import Image
    except ImportError:
        rows=b''.join(b'\0'+rgba[y*width*4:(y+1)*width*4] for y in range(height))
        def chunk(tag,data):
            return struct.pack('>I',len(data))+tag+data+struct.pack('>I',zlib.crc32(tag+data)&0xffffffff)
        raw=b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',width,height,8,6,0,0,0))+chunk(b'IDAT',zlib.compress(raw,2))+chunk(b'IEND',b'')
        with Path(path).open('xb') as f:
            f.write(raw)
        return
    with Image.frombytes('RGBA',(width,height),rgba) as im:
        im.save(path,compress_level=2)

def _target(dr,output,one):
    dest=Path(output).expanduser() if output else Path(tempfile.gettempdir())/('jy-preview-'+uuid.uuid4().hex)
    if not output and output is not None:
        raise ValueError('输出路径不能为空')
    if dest.is_symlink():
        raise ValueError('不向符号链接写入预览')
    dest=dest.resolve()
    if dest.exists():
        raise FileExistsError('预览目标已存在，请指定新文件或新目录')
    if any((p/'draft_content.json').is_file() or (p/'draft_info.json').is_file() or p==dr.root for p in dest.parents):
        raise ValueError('预览输出须在工程目录外')
    if dest.suffix.lower()=='.png':
        if not one:
            raise ValueError('多帧请指定新的输出目录')
        return dest,True
    if dest.suffix.lower() in ('.jpg','.jpeg','.gif','.mp4','.webp','.mov'):
        raise ValueError('输出请指定 .png 或新目录')
    return dest,False

def _validate(report,times,spec):
    rows=report.get('frames',[])
    if len(rows)!=len(times):
        raise RuntimeError('后台返回的帧数量不匹配')
    count=-1
    for t,r in zip(times,rows):
        if (r.get('requested_us')!=t or r['render_count']<=max(0,count) or
            any(r[k]<0 or abs(r[k]-t)>spec['toleranceUs'] for k in ('packet_us','video_pts_us','position_us'))):
            raise RuntimeError('未确认画面属于请求的时间点，拒绝返回旧帧')
        count=r['render_count']

def preview_project(project,at,output=None,*,timeline=None,ops=None,expected_revision=None,max_edge=1280,timeout=60):
    """Render composite timeline PNGs in a private process. at is microseconds. Never save ops."""
    if not 1<=timeout<=600:
        raise ValueError('超时须在 1–600 秒内')
    dr=Draft(project,timeline)
    if expected_revision and expected_revision!=dr.revision:
        raise Conflict('预览所指定的草稿版本已变更')
    d=dr.data
    is_open=dr.is_open()
    if ops is not None:
        from .jy_cli import run_ops
        if isinstance(ops,dict):
            ops=ops.get('ops')
        if not isinstance(ops,list) or not ops:
            raise ValueError('预演操作须为非空数组')
        before=_snapshot(d)
        run_ops(d,ops,out=None)
        O.finalize(d)
        _check(d,before)
    fps=O.fps(d)
    duration=d.get('duration',0)
    requested=[at] if isinstance(at,int) else at
    sampled=_frame_times(requested,duration,fps)
    times=list(dict.fromkeys(sampled))
    width,height=_geometry(d,max_edge)
    dest,single=_target(dr,output,len(requested)==1)
    issues=_prepare(d,dr.root,times)
    spec=dict(width=width,height=height,duration=duration,times=times,
              toleranceUs=max(1,math.ceil(.5*O.US/fps)),timeoutMs=min(15000,int(timeout*1000)))
    _unchanged(dr)
    root=Path(tempfile.gettempdir()).resolve()
    if root.is_relative_to(dr.root):
        raise ValueError('请将系统临时目录设在工程外')
    with tempfile.TemporaryDirectory(prefix='jy_render_',dir=root) as folder:
        work=Path(folder)
        (work/'draft.json').write_text(json.dumps(d,ensure_ascii=False,allow_nan=False),encoding='utf8')
        report,version=_engine(work,spec,timeout)
        _validate(report,times,spec)
        for i in range(len(times)):
            raw=work/f'{i}.rgba'
            if not raw.is_file() or raw.stat().st_size!=width*height*4:
                raise RuntimeError('后台帧数据不完整')
            _write_png(work/f'{i}.png',raw.read_bytes(),width,height)
            raw.unlink()
        _unchanged(dr)
        # Publish only after all frames validate. Never overwrite another run.
        frames=[]
        created=[]
        new_dir=False
        try:
            if single:
                dest.parent.mkdir(parents=True,exist_ok=True)
            else:
                dest.mkdir(parents=True,exist_ok=False)
                new_dir=True
            for order,(req,t) in enumerate(zip(requested,sampled),1):
                i=times.index(t)
                file=dest if single else dest/f'{order:02}_{t:012d}us.png'
                with file.open('xb') as f:
                    created.append(file)
                    f.write((work/f'{i}.png').read_bytes())
                row=report['frames'][i]
                frames.append(dict(at_us=req,sampled_us=t,rendered_us=row['video_pts_us'],
                              output=str(file)))
            _unchanged(dr)
        except BaseException:
            for file in created:
                file.unlink(missing_ok=True)
            if new_dir and not any(dest.iterdir()):
                dest.rmdir()
            raise
    return dict(view='native_composite',composited=True,engine='Jianying videoeditor',version=version,
        timeline=dr.timeline,revision=dr.revision,open=is_open,snapshot='proposed' if ops is not None else 'saved',
        saved=False,source_size=report['source_size'],size=[width,height],duration=duration,fps=fps,
        issues=issues,frames=frames)
