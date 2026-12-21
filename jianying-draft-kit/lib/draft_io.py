"""Draft snapshots, version-aware routing and guarded writes."""
import json
import os
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

_CRYPTO = {}

# 草稿内容文件名：Windows 及多时间线版是 draft_content.json；Mac 12.x 单时间线版是 draft_info.json（结构相同）。
# Mac 版保存时会同时写出一份字节一致的副本 template-2.tmp，写入时当作镜像一起更新。
CONTENT_NAMES = ("draft_content.json", "draft_info.json")
MIRROR_NAMES = {"draft_info.json": "template-2.tmp"}


def _get_crypto():
    if "c" not in _CRYPTO:
        from .jy_crypto import JyCrypto
        _CRYPTO["c"] = JyCrypto()
    return _CRYPTO["c"]


def _is_encrypted_bytes(raw):
    return not raw.lstrip(b"\xef\xbb\xbf \r\n\t").startswith(b"{")


def read_shared(path):
    """共享删除读（Windows: FILE_SHARE_READ|WRITE|DELETE）。
    普通 open 在读取期间禁止替换文件；若恰逢剪映保存（临时文件替换真源/工程索引），
    剪映会弹"保存草稿失败"（2026-12-06 实测：只读 project.json 也会撞上）。读工程文件一律走这里。
    macOS 没有 Windows 那种强制共享锁，普通读取不会阻止剪映替换文件，直接读即可。"""
    if os.name != "nt":
        return Path(path).read_bytes()
    import ctypes
    import msvcrt
    from ctypes import wintypes as wt
    k32 = ctypes.windll.kernel32
    k32.CreateFileW.restype = wt.HANDLE
    k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
    h = k32.CreateFileW(str(path), 0x80000000, 0x7, None, 3, 0x80, None)
    if h is None or h == ctypes.c_void_p(-1).value:
        raise FileNotFoundError("无法打开: %s" % path)
    fd = msvcrt.open_osfhandle(h, os.O_RDONLY | os.O_BINARY)
    with os.fdopen(fd, "rb") as f:
        return f.read()


class Conflict(RuntimeError):
    """Stale or ambiguous draft; re-read instead of forcing the save."""


def _stat(path):
    try:
        s=path.stat()
        return s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns
    except FileNotFoundError:
        return None


def _route(path,timeline=None):
    p=Path(path).resolve(strict=True)
    if p.is_dir():
        file=next((p/n for n in CONTENT_NAMES if (p/n).is_file()),p/'draft_content.json')
    else:
        file=p
    root=file.parent
    explicit=root.parent.name.lower()=='timelines'
    if explicit:
        if timeline and timeline!=root.name:
            raise Conflict('时间线参数和文件路径不一致')
        timeline=root.name
        root=root.parent.parent
    index=root/'Timelines'/'project.json'
    stamp=_stat(index)
    rows=[]
    active=None
    mirror=None
    if stamp is not None:
        catalog=json.loads(read_shared(index).decode('utf-8-sig'))
        rows=[r for r in catalog.get('timelines',[]) if not r.get('is_marked_delete')]
        if not rows or _stat(index)!=stamp:
            raise Conflict('工程时间线为空或正在变化')
        active=catalog.get('main_timeline_id') or max(enumerate(rows),key=lambda z:(z[1].get('update_time') or 0,z[0]))[1]['id']
        if active not in {r['id'] for r in rows}:
            raise Conflict('主时间线不存在或已删除，拒绝猜测写入目标')
        timeline=timeline or active
        if sum(row['id']==timeline for row in rows)!=1 or Path(timeline).name!=timeline or timeline in ('.','..'):
            raise Conflict('时间线不存在或不唯一')
        # 多时间线目录里的内容文件：Windows 叫 draft_content.json，Mac 12.x 迁移后叫 draft_info.json
        tdir=root/'Timelines'/timeline
        file=next((tdir/n for n in CONTENT_NAMES if (tdir/n).is_file()),tdir/'draft_content.json')
        if timeline==active:
            # 工程根目录的内容文件若是当前时间线的镜像（单时间线布局、Windows 多时间线布局）就一起更新；
            # Mac 多时间线布局里根目录只是一个不含 tracks 的摘要，不能被整条时间线覆盖
            top=next((root/n for n in CONTENT_NAMES if (root/n).is_file()),None)
            if top is not None and _is_timeline_mirror(top):
                mirror=top
    elif timeline is not None and not explicit:
        raise Conflict('没有时间线索引')
    if not file.is_file() or root not in file.resolve().parents:
        raise FileNotFoundError('目标时间线不可用，拒绝回退到根镜像: %s'%file)
    # Mac 12.x 的 draft_info.json 旁边有一份同内容的 template-2.tmp，剪映下次启动会读它，必须一起更新。
    # 多时间线布局里它跟在各 Timelines/<id>/ 目录内，不是工程根目录那份摘要的副本
    if mirror is None and file.name in MIRROR_NAMES:
        side=file.parent/MIRROR_NAMES[file.name]
        if side.is_file() and not side.is_symlink():
            mirror=side
    return root,file,mirror,index,stamp,rows,active,timeline


def _is_timeline_mirror(path):
    try:
        return isinstance(_read_json(read_shared(path)).get('tracks'),list)
    except Exception:  # noqa: BLE001 - 读不出就当不是镜像，宁可不写
        return False


def resolve_draft_file(path):
    return _route(path)[1:3]


def _read_json(raw):
    if _is_encrypted_bytes(raw):
        raw=_get_crypto().decrypt_bytes(raw)
    return json.loads(raw.decode('utf-8-sig'))


def normalize_tracks(data):
    """剪映保存空轨道时可能省略 segments 键（Mac 12.0.0 迁移后的 draft_info.json 就是这样），
    库里很多地方按 t['segments'] 直接取；读入时统一补成空列表，写回时多出的空列表剪映也接受。"""
    for t in data.get('tracks') or []:
        if isinstance(t,dict) and t.get('segments') is None:
            t['segments']=[]
    return data


def _atomic(path,payload,before):
    with tempfile.NamedTemporaryFile(dir=path.parent,prefix='.jy-',suffix='.swap.tmp',delete=False) as f:
        tmp=Path(f.name)
        try:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        before()
        os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)


@contextmanager
def _exclusive(root):
    # OS lock is released if a writer exits unexpectedly. No stale marker in the draft.
    import hashlib
    key=hashlib.sha256(os.path.normcase(str(root)).encode()).hexdigest()[:32]
    directory=Path(tempfile.gettempdir())/'jianying-draft-kit'
    directory.mkdir(exist_ok=True)
    with (directory/(key+'.lck')).open('a+b') as stream:
        stream.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as err:
            raise Conflict('已有任务正在写此工程') from err
        yield


def backup_folder(root,base):
    root=Path(root).resolve()
    base=Path(base or os.getenv('JY_BACKUP_DIR') or (Path.home()/'.jianying-draft-kit'/'backups'))
    dest=(base/root.name/(time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:12])).resolve()
    if root==dest or root in dest.parents:
        raise ValueError('备份必须放在工程目录之外')
    dest.mkdir(parents=True)
    return dest


class Draft:
    """One saved timeline. The application owns open drafts."""
    def __init__(self,path,timeline=None):
        (self.root,self.source,self.mirror,self.index,self.index_stamp,
         self.timelines,self.active,self.timeline)=_route(path,timeline)
        self.path=self.source
        self.meta=self.root/'draft_meta_info.json'
        self._observed=[p for p in [self.source,self.mirror,self.meta,self.index] if p is not None]
        self._stamps={p:_stat(p) for p in self._observed}
        self._stamps[self.index]=self.index_stamp
        self._blob=read_shared(self.source)
        self.was_encrypted=_is_encrypted_bytes(self._blob)
        self.data=_read_json(self._blob)
        # 剪映新建还没放片段的时间线不写 tracks 键（多时间线工程的主时间线常常就是这样），当作空轨处理
        empty_ok='tracks' not in self.data and isinstance(self.data.get('canvas_config'),dict)
        if not (isinstance(self.data.get('tracks'),list) or empty_ok) or not isinstance(self.data.get('materials'),dict):
            raise ValueError("草稿结构不兼容，缺少 tracks 或 materials")
        self.data.setdefault('tracks',[])
        normalize_tracks(self.data)
        self._pending_index=None
        self._original_media=self._media_ids()
        self.last_backup=None
        if _stat(self.source)!=self._stamps[self.source] or _stat(self.index)!=self.index_stamp:
            raise Conflict('读取时工程已变化')

    def _media(self):
        def used_media(data):
            mats=data.get('materials') or {}
            used={s.get('material_id') for t in data.get('tracks',[]) for s in t.get('segments',[])}
            for cat in ('videos','audios','photos'):
                for m in mats.get(cat,[]) or []:
                    if isinstance(m,dict) and m.get('id') in used:
                        yield cat,m
            for m in mats.get('drafts',[]) or []:
                if isinstance(m,dict) and isinstance(m.get('draft'),dict):
                    yield from used_media(m['draft'])
        yield from used_media(self.data)

    def _media_ids(self):
        return {m['id'] for cat,m in self._media() if m.get('id')}

    @property
    def revision(self):
        # Opaque optimistic concurrency token for a read followed by a different process.
        import hashlib
        h=hashlib.sha256(self._blob)
        h.update(repr((str(self.root),self.timeline,self._stamps)).encode())
        return h.hexdigest()

    def is_open(self):
        return any(os.path.lexists(p/'.locked') for p in {self.root,self.source.parent})

    def check(self,compare=False):
        if self.is_open():
            raise Conflict('工程已打开或有 .locked，拒绝写入')
        for p,expected in self._stamps.items():
            if _stat(p)!=expected:
                raise Conflict('文件有变化，先重新读取: %s'%p.name)
        if compare and read_shared(self.source)!=self._blob:
            raise Conflict('工程内容已被修改')

    def _backups(self,base):
        return backup_folder(self.root,base)

    def backup(self,suffix='.bak'):
        self.check(True)
        if Path('source'+suffix).name!='source'+suffix:
            raise ValueError('非法备份后缀')
        bak=self._backups(None)/(self.source.name+suffix)
        bak.write_bytes(self._blob)
        return bak

    def save(self,path=None,*,backup_dir=None,sync_meta=True):
        from .jy_project import dump_json
        if path is not None and Path(path).resolve()!=self.source:
            out=Path(path).resolve()
            if self.root in out.parents or out.name in CONTENT_NAMES:
                raise ValueError('不能通过另存覆盖工程')
            with out.open('x',encoding='utf-8') as f:
                json.dump(self.data,f,ensure_ascii=False,allow_nan=False)
            return out
        with _exclusive(self.root):
            self.check(True)
            blob=dump_json(self.data,self.was_encrypted)
            if _read_json(blob)!=self.data:
                raise ValueError('写入前序列化比对失败')
            payload={self.source:blob}
            if self.mirror:
                payload[self.mirror]=blob
            if self._pending_index is not None:
                payload[self.index]=self._pending_index
            if sync_meta and self.meta.is_file():
                old=read_shared(self.meta)
                obj=_read_json(old)
                duration=int(self.data.get('duration',0))
                changed=False
                if self.timeline==self.active and obj.get('tm_duration')!=duration:
                    obj['tm_duration']=duration
                    changed=True
                new_media=self._media_ids()-self._original_media
                if new_media:
                    from .jy_project import add_to_bin
                    for cat,m in self._media():
                        if m.get('id') in new_media and m.get('path') and m.get('local_material_id'):
                            kind='audio' if cat=='audios' else 'photo' if m.get('type')=='photo' else 'video'
                            add_to_bin(obj,m,kind)
                            changed=True
                if changed:
                    payload[self.meta]=dump_json(obj,_is_encrypted_bytes(old))
            originals={p:read_shared(p) for p in payload}
            self.check(True)
            bak=self._backups(backup_dir)
            self.last_backup=bak
            for p,old in originals.items():
                f=bak/p.relative_to(self.root)
                f.parent.mkdir(parents=True,exist_ok=True)
                f.write_bytes(old)
                if f.read_bytes()!=old:
                    raise IOError('备份校验失败')
            self.check(True)
            done=[]
            try:
                for p,raw in payload.items():
                    _atomic(p,raw,self.check)
                    done.append(p)
                    self._stamps[p]=_stat(p)
                    if p==self.index:
                        self.index_stamp=self._stamps[p]
                self.check()
                for p,raw in payload.items():
                    if read_shared(p)!=raw:
                        raise Conflict('保存后比对失败')
                self._blob=blob
                self._pending_index=None
                self._original_media=self._media_ids()
            except BaseException as err:
                # Never restore a path over a newer manual edit or an open draft.
                left=[]
                for p in reversed(done):
                    try:
                        def guard():
                            if self.is_open() or _stat(self.index)!=self.index_stamp or read_shared(p)!=payload[p]:
                                raise Conflict('目标状态变化')
                        _atomic(p,originals[p],guard)
                        self._stamps[p]=_stat(p)
                        if p==self.index:
                            self.index_stamp=self._stamps[p]
                    except Exception:
                        left.append(str(p))
                raise Conflict('保存失败 %s，备份 %s，需核对 %s'%(err,bak,left)) from err
            return bak

    @property
    def tracks(self):
        return self.data['tracks']

    @property
    def materials(self):
        return self.data['materials']

    @property
    def duration(self):
        return self.data.get('duration',0)

    @duration.setter
    def duration(self,value):
        self.data['duration']=value
