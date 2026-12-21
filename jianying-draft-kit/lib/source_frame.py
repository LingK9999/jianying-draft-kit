"""Optional local source preview for AI inspection. No editor or network."""
from pathlib import Path
import subprocess
from . import jy_ops as O
from .draft_io import Draft


def source_frame(project,seg,at,output,*,timeline=None):
    """Save one source frame. 'at' is an absolute timeline time in microseconds."""
    dr=Draft(project,timeline)
    d=dr.data
    s=O._seg(d,seg)
    t=s['target_timerange']
    if not t.get('start',0)<=at<t.get('start',0)+t['duration']:
        raise ValueError('时间不在选中片段内')
    if O.segment_kind(d,s) not in ('photo','video') or s.get('reverse'):
        raise ValueError('仅支持正放视频和图片')
    m=O.mat_index(d)[s['material_id']][1]
    path=Path(m.get('path') or '')
    dest=Path(output).resolve()
    if m.get('draft_path') or not path.is_absolute() or not path.is_file():
        raise ValueError('未定位到本地原文件')
    if dr.root in dest.parents or dest.suffix.lower()!='.png' or dest.exists():
        raise ValueError('需要工程外未占用的 .png 路径')
    source=0 if m.get('type')=='photo' else O.to_source_time(d,s,at)
    r=s.get('source_timerange') or {}
    if m.get('type')!='photo' and (source<0 or source>=r.get('start',0)+r.get('duration',0)):
        raise ValueError('无对应源帧，可能处于定格区间')
    run=subprocess.run([O.media_tool('ffmpeg'),'-v','error','-nostdin','-ss','%.6f'%(source/O.US),
                        '-protocol_whitelist','file,pipe','-i',str(path),'-map','0:v:0','-frames:v','1',
                        '-vf','scale=min(1280\\,iw):-2','-f','image2pipe','-c:v','png','-'],
                       capture_output=True,timeout=25)
    if run.returncode or not run.stdout.startswith(b'\x89PNG'):
        raise ValueError('源帧读取失败 '+run.stderr.decode('utf-8','replace')[:170])
    with dest.open('xb') as f:
        f.write(run.stdout)
    return dict(view='source_only',composited=False,segment=s['id'],timeline_us=at,
                requested_source_us=source,output=str(dest))
