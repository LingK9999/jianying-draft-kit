"""One entry point for Python and command-line edits."""
import json
from .draft_io import Draft
from .analysis import analyze
from . import jy_ops as O


def inspect_project(project, *, timeline=None, inside=None, **query):
    dr=Draft(project,timeline)
    data=dr.data
    parents=[]
    if inside:
        from .compound import _child
        for sid in ([inside] if isinstance(inside,str) else inside):
            s=O._seg(data,sid)
            _,data=_child(data,s)
            parents.append(dict(segment=s['id'],draft=data.get('id'),name=data.get('name'),
                           target=s['target_timerange'],source=s.get('source_timerange')))
    result=analyze(data,project_root=dr.root,**query)
    if parents:
        result['parents']=parents
    result.update(revision=dr.revision,timeline=dr.timeline,active=dr.active,open=dr.is_open(),
                  timelines=[{k:r.get(k) for k in ('id','name','update_time')} for r in dr.timelines])
    return result


def _snapshot(d):
    index=O.mat_index(d)
    windows={}
    missing=set()
    for t in d['tracks']:
        for s in t.get('segments',[]):
            r=s['target_timerange']
            windows[s['id']]=(t.get('id'),r.get('start',0),r.get('duration'))
            for mid in [s.get('material_id')]+(s.get('extra_material_refs') or []):
                if mid and mid not in index:
                    missing.add((s['id'],mid))
    return windows,missing


def _check(d,previous=None):
    ids=set()
    for t in d['tracks']:
        for s in t.get('segments',[]):
            sid=s['id']
            if sid in ids:
                raise ValueError('重复片段 ID: '+sid)
            ids.add(sid)
            r=s['target_timerange']
            if r.get('start',0)<0 or r['duration']<=0:
                raise ValueError('非法时间范围: '+sid)
    if previous is not None:
        from .native import _check_windows
        before,old_missing=previous
        now,missing=_snapshot(d)
        new=missing-old_missing
        if new:
            raise ValueError('出现新的悬空引用 '+str(next(iter(new))))
        for t in d['tracks']:
            changed={s['id']:s['target_timerange'] for s in t.get('segments',[])
                     if before.get(s['id'])!=now[s['id']]}
            if changed:
                _check_windows(t,changed)
                t['segments'].sort(key=lambda s:s['target_timerange'].get('start',0))
    json.dumps(d,ensure_ascii=False,allow_nan=False)


def _public(value):
    if isinstance(value,(tuple,list)):
        return [_public(v) for v in value]
    if isinstance(value,dict) and 'id' in value:
        return {k:value[k] for k in ('id','name','type','target_timerange','material_id') if k in value}
    return value


def execute(project,ops,*,dry_run=False,timeline=None,backup_dir=None,sync_meta=True,expected_revision=None):
    """Modify one closed draft. On validation failure nothing is saved."""
    from .jy_cli import run_ops
    if isinstance(ops,dict):
        ops=ops.get('ops')
    if not isinstance(ops,list) or not ops:
        raise ValueError('需要非空操作数组')
    dr=Draft(project,timeline)
    if expected_revision and expected_revision!=dr.revision:
        from .draft_io import Conflict
        raise Conflict('检查后工程已更改，请重新定位片段')
    read_only=all(isinstance(op,dict) and isinstance(op.get('fn'),str) and
                  (op['fn'].startswith(('get_','find_','has_','list_','to_')) or op['fn'] in
                   {'segment_at','track_state','track_kind','segment_kind','tracks_of','curve_points',
                    'ref_materials','canvas_size','fps','uses_float_render','adjust_bundle','empty_tail'})
                  for op in ops)
    if not read_only:
        dr.check()
    previous=None if read_only else _snapshot(dr.data)
    revision=dr.revision
    before=dr.duration
    result=run_ops(dr.data,ops,out=None)
    if not read_only:
        O.finalize(dr.data)
        _check(dr.data,previous)
    report=dict(timeline=dr.timeline,revision=revision,previous_duration=before,duration=dr.duration,
                saved=False,verified=False,dry_run=dry_run,backup=None,
                results=[dict(index=i,fn=ops[i]['fn'],result=ret if read_only else _public(ret)) for i,ret in result.items()])
    json.dumps(report,ensure_ascii=False,allow_nan=False)
    report['read_only']=read_only
    if not dry_run and not read_only:
        backup=dr.save(backup_dir=backup_dir,sync_meta=sync_meta)
        report.update(saved=True,verified=True,backup=str(backup),revision=dr.revision)
    return report
