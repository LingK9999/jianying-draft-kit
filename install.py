r"""Current-user installation of one local Agent Skill. Offline, never replaces a folder.
Windows: installs to %USERPROFILE%\.agents\skills and links %USERPROFILE%\.claude\skills via junction.
macOS:   installs to ~/.agents/skills and links ~/.claude/skills via symbolic link."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile

NAME = "jianying-draft-kit"
SOURCE = Path(__file__).resolve().parent / NAME
# Generated from the distribution files.
MANIFEST = {
    "SKILL.md": "c0713f149fe56d00de11f930fd5cb0ee2889a6a6822686c9040afe1d7fc23476",
    "config/jianying_resource_templates.json": "c9d3cb60e4a125853cec43bd9800ec3e6dba497a4e32099106a5d6b492a6a1c6",
    "config/local_names.json": "df1e90cf0e0f39c5297facc6f29f7cbe64d0e12a930ac82e94e2318556b204cb",
    "jianying.py": "3ccb9d0935477b1e00b5b17b0ebdca4f51ee156eb9d71f7a0de218823fca5ae3",
    "jy.py": "4a03fd6807012019799131bec40b512681bd43074eebdd237444dcb4ec8a3d55",
    "lib/__init__.py": "a050af2fd851a91d4fc8861bbccc2648717846d746a8e71ff1474cb18626bc4e",
    "lib/analysis.py": "315a70adf25e390107f6b0bd1c4fd3fed90191dc3eb41fdb06ec7cfc57dcf3a7",
    "lib/assets.py": "a7bc52ece14aebcb540ff91a84ca8e085d371004ca2e4512be7a4a392ef6c698",
    "lib/batch.py": "aa5fc542a2e8f11b686663bd4a9a996b3f1f283432225f5849868a0c427f477c",
    "lib/captions.py": "88008f52fa8f71b7981bb0666aca60ca47912bf959453575be60ed1331d46ab7",
    "lib/compound.py": "2fd96d2fd73767caf9802cb0c6c0d04adb32d29bd45197242f802ac32a83f134",
    "lib/draft_io.py": "5087e27c7ba32ce42c531beab7cf703160008239bd79d41883dda5193afaae96",
    "lib/draft_query.py": "11b18a7ee33fa9478d5dfa6e76f47abf8fb32ee410e06a931fb210dcbb2480fe",
    "lib/jy_cli.py": "91f441780b8bc3a102f5a6a5085da8b19a30e520be10d80ac5faa461e5974606",
    "lib/jy_crypto.py": "4f234539fd614491791caefe2493abd8482d5df64dcbf0c8b53af281cc85d798",
    "lib/jy_effects.py": "e7ec7a20bf03bd6a03599854e5aa938befb4753b38427b758626c23ee0f8cc47",
    "lib/jy_ops.py": "420fb5f65dadf62e6aa16dcbcf372a1fb6af593467854cc135310c4b46d8c228",
    "lib/jy_project.py": "c74d162b4be0cd6a6c832cab7d6b24597bb254913253bea4650bb5f33fcf5c62",
    "lib/layout.py": "22246d0c1e0ce9881fbbb905e7b558824ad56eb2c6b59f42d1fdf698c52aea56",
    "lib/native.py": "4df861fed84734736170875f0604eafbfd98aa1e2ae101f1e7cb9f0190ac42e1",
    "lib/preview.py": "2c82744eeb06d43a2cc8db9c501aada15e46c609459a0fbbe946c2397f9d4c7b",
    "lib/preview_worker.cjs": "9394d589ca640f61edef641bb2fce838a44515e758175fa767708509d18d0e68",
    "lib/segment_builder.py": "9f1cf1f8af026a6b3d280db0bd1b14e3dc27b691ef4e0f5dea053e215b22e0f3",
    "lib/source_frame.py": "a85e47ee6bac83cf61573084f073995429eba21464a3d50a2fa8871db24de984",
    "lib/templates.py": "4a8bf3863e12b4a2cfbc198df310b18222ea55d369e0972372b9e153bab85792",
    "lib/translate.py": "7c0837b0b2f8bc2d8c14fe192b290d33751f328af7e42db7418f5646c7bfc6ce",
    "lib/utils.py": "faa910850492d3a499980d4187f38bfc41e3925b558373c2c0a2221e8c9d83ef",
    "references/operations.md": "a23e3b6ebfdc323e5e211b6ff7a75b590db86332a8eaba61f17104c1505773a2",
    "references/packaging.md": "d2e49813f9da7565876214a943002dcb379de06f449b9af73dc7e5f95a7e4af2",
    "references/preview.md": "0510bb86200116b05870d3e170cb61c67bb1b70c060db1cd279bb38d2ffe2614",
    "references/view.md": "b578483983c8104f07d6eb209f7873978c70fe47dc15d0311827d4fb99c25cdf",
    "runtime/6.8.0.12267/msvcp140.dll": "ba92e643485cb58f58dcefbb00c7612b753fdfb499a52ec7bb0681e4d8538ef9",
    "runtime/6.8.0.12267/msvcp140_codecvt_ids.dll": "a455fc2ba4307faf7a6691f98fd03dbf09506f73580c470dd475e100715744e2",
    "runtime/6.8.0.12267/vcruntime140.dll": "f49d245e21d6c37a593f46f51587e857aedd540b58f34185d1ee0f165e41d9cb",
    "runtime/6.8.0.12267/vcruntime140_1.dll": "e482ec48b05a15c75b4a3262f14b485facd236d5976ba1f4eea5bcf6a5bf9be2",
    "runtime/6.8.0.12267/videoeditor.dll_d_a649d7b3": "9f86b853ecee2fcb62abda25fdc37901a1ca5c22d32f11e32159b64e7d65f69b",
    "runtime/README.md": "1f92ca365f9edb66a216c2a192aa408c15ccddd311e4c2f80177b9d672b6ab8e",
}

def verify(directory):
    for rel, checksum in MANIFEST.items():
        p = directory / rel
        if (not p.is_file() or p.resolve().parent != (directory.resolve()/rel).parent
                or p.is_symlink() or hashlib.sha256(p.read_bytes()).hexdigest() != checksum):
            raise ValueError(f"文件缺失或与此包不符，已保留原内容，未覆盖。请检查 {p}")
    if not MANIFEST:
        raise ValueError("文件清单为空，请使用已打包的安装程序。")

def ensure_copy(path):
    if os.path.lexists(path):
        verify(path)
        print(f"已存在，保持原样  {path}")
        return
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent,prefix=".jy-stage-") as staging:
        new = Path(staging)/"payload"
        for rel in MANIFEST:
            (new/rel).parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(SOURCE/rel,new/rel)
        verify(new)
        new.rename(path)  # Windows refuses to replace an existing directory.
    print(f"已安装  {path}")

def connect(main,alias,check):
    if os.path.lexists(alias):
        if alias.samefile(main):
            print(f"Claude Code 已共用主目录  {alias}")
        else:
            verify(alias)
            print(f"Claude Code 已有相同内容的独立副本，保留原样  {alias}")
        return
    if check:
        raise ValueError(f"找不到 Claude Code 入口  {alias}")
    alias.parent.mkdir(parents=True,exist_ok=True)
    try:
        if os.name!="nt":
            # macOS：目录符号链接，Claude Code 跟随链接读取。先建临时名再改成正式名，失败不留空壳。
            link=alias.parent/(".jy-link-"+os.urandom(4).hex())
            os.symlink(main.resolve(),link,target_is_directory=True)
            if not link.samefile(main):
                raise OSError("新链接未指向共享目录")
            link.rename(alias)
        else:
            from _winapi import CreateJunction
            # A failed junction creation may leave an empty directory. Keep that
            # outside the final name so the plain-copy fallback still works.
            with tempfile.TemporaryDirectory(dir=alias.parent,prefix=".jy-link-") as temp:
                link=Path(temp)/"link"
                CreateJunction(str(main.resolve()),str(link))
                if not link.samefile(main):
                    raise OSError("新联接未指向共享目录")
                link.rename(alias)
    except (ImportError, OSError, AttributeError) as e:
        if os.path.lexists(alias):
            raise
        print(f"无法建立目录链接，改用独立副本。{e}")
        ensure_copy(alias)
        return
    if not alias.samefile(main):
        raise ValueError(f"Claude Code 入口需要检查  {alias}")
    print(f"已关联 Claude Code  {alias}")

def main():
    args=argparse.ArgumentParser(description="为当前用户安装剪映本地草稿 Skill（Windows / macOS）。")
    args.add_argument("--shared-only",action="store_true",help="仅安装或检查 .agents 下的主目录")
    args.add_argument("--check",action="store_true",help="只核对已安装的文件，不做修改")
    opt=args.parse_args()
    mac=sys.platform=="darwin"
    if (os.name!="nt" and not mac) or sys.maxsize<=2**32 or sys.version_info<(3,10):
        raise ValueError("请使用 Windows 或 macOS 的 64 位 Python 3.10 以上版本，推荐 Python 3.12。")
    home=Path.home()
    shared=home/".agents"/"skills"/NAME
    claude=home/".claude"/"skills"/NAME
    if opt.check:
        verify(shared)
        print(f"公共目录文件一致  {shared}")
    else:
        verify(SOURCE)
        ensure_copy(shared)
    if not opt.shared_only:
        connect(shared,claude,opt.check)
    old=home/".codex"/"skills"/NAME
    if old.is_dir() and not old.samefile(shared):
        print("另有同名 Codex 本地版，已保留。遇到同名选项请按路径选择 .agents 版。")
    py="python3" if mac else "python"
    if not opt.check:
        print("安装完成。重新打开本地 AI 工具或新建对话，使用 jianying-draft-kit。")
        if mac:
            print("提示：图片导入和预览需要 Pillow，建议 python3 -m pip install Pillow cryptography（后者可选，加密快数百倍）。")
    print(f'独立入口  {py} -X utf8 "{shared / "jianying.py"}" api --json"')

if __name__=="__main__":
    try:
        main()
    except (ValueError, OSError) as e:
        print("未全部完成。",e,file=sys.stderr)
        raise SystemExit(1)
