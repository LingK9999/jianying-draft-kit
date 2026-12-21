# 自带运行库（草稿加解密，仅 Windows）

本目录是 Windows 上 `lib/jy_crypto.py` 优先调用的剪映组件，用来读取和回写加密的草稿文件。技能的其它功能不使用它。

**macOS 不需要这个目录。** Mac 版 `lib/jy_crypto.py` 用内置的纯 Python 实现（见该文件开头说明：AES-256-GCM，密钥/IV 按固定偏移嵌在 Base64 文本里，常量表与本目录 videoeditor.dll 中的一致，密文格式跨平台通用）。新版剪映的 DLL/dylib 在 decrypt 入口加了宿主进程白名单和代码签名校验，Python 进程不在名单里会被直接拒绝并返回空，这就是 Windows 版一直随包带 6.8 版 DLL 的原因；纯 Python 实现不经过那个入口，不受影响。Windows 找不到本目录的 DLL 时也会自动回退到纯 Python 实现。

| 文件 | 来源 | 大小 |
|---|---|---|
| `6.8.0.12267/videoeditor.dll_d_a649d7b3` | 剪映专业版 6.8.0.12267 自带 | 39.3 MB |
| `6.8.0.12267/msvcp140.dll`、`msvcp140_codecvt_ids.dll`、`vcruntime140.dll`、`vcruntime140_1.dll` | 同一安装目录里的微软 VC++ 2015-2022 运行库（14.29），是 `videoeditor.dll` 的依赖 | 共 0.7 MB |

- 只用到 `videoeditor.dll` 里 `EncryptUtils` 的 `decrypt`、`encrypt`、`enable` 三个导出函数。
- 为什么用 6.8：实测 11.7 和 12.0.8 自带的 `videoeditor.dll` 直接调用时解密返回空；6.8 这一份可以解密 5.9、11.7、12.0.8 写出的草稿，也可以回加密。文件名后的 `_d_a649d7b3` 是剪映自己加的后缀，保持原名。
- 这 5 个文件就是全部依赖。`videoeditor.dll` 不依赖剪映的其它文件，剩下的（`KERNEL32`、`USER32`、`ole32`、`ADVAPI32` 和系统 C 运行库）由 Windows 提供。后 4 个文件按导入表里的名字存放。
- 查找顺序见 `lib/jy_crypto.py` 的 `find_dll`：环境变量 `JY_CRYPTO_DLL` → 本目录 → 本机残留的旧版剪映目录。

版权：`videoeditor.dll` 归剪映所有，VC++ 运行库归 Microsoft 所有。本目录供已安装剪映的用户在本机运行该技能，请勿单独取出或公开传播。
