# -*- coding: utf-8 -*-
"""剪映加密草稿底层加解密。

两种后端，接口相同（decrypt_bytes / encrypt_bytes），由 JyCrypto() 按平台自动选择：

1. 纯 Python（macOS 默认；Windows 找不到运行库时也回退到它）
   复现剪映 libvideoeditor.dll / libvideoeditor.dylib 中 EncryptUtils::decrypt_v1 的流程
   （逆向自剪映 Mac 12.0.0 的 libvideoeditor.dylib，并与 Windows 6.8.0.12267 的
   videoeditor.dll 交叉核对，两边的常量表完全一致，密文格式跨平台通用）：
   - 文件是 Base64 文本。开头 131 个字符里嵌着 12 个 4 字节块（KeyIVMuxer）：
     偏移 0,7,20,33,40,47,59,66 共 32 字节是 AES-256 密钥，偏移 76,89,99,127 共 16 字节是 IV。
   - 其余字符按 Base64 解码，得到 "密文 ‖ 16 字节 GCM 标签"，AES-256-GCM（Rijndael）解密，
     无附加认证数据。16 字节 IV 按 NIST SP 800-38D 走非 96 位 IV 的 J0 推导。
   - 新版剪映（Mac 12.0.0 的 dylib、Windows 11.7/12.0.8 的 dll）在 decrypt 入口加了
     "宿主进程白名单 + 代码签名"校验，不在白名单里的进程直接返回空；6.8 的 dll 没有这道检查，
     这是 Windows 版一直随包带 6.8 dll 的原因。纯 Python 实现不经过那个入口，所以不受影响。
   - 剪映读文件前先用 maybeEncrypted() 检查首字符是否在 [0-9A-Ja-j]，不是就当明文解析、失败则退回 .bak。
     所以加密时密钥/IV 块只能从这 36 个字符里取（剪映自己写出的密文也全是）。
   - AES-GCM 优先用已安装的 cryptography 包（快），没有就用本文件末尾的纯 Python 实现
     （无第三方依赖，13 KB 的草稿约 0.05 秒，1 MB 约 2 秒）。想要更快：python -m pip install cryptography

2. Windows DLL（原方案，保持不变）：ctypes 按 MSVC x64 ABI 直调随包
   runtime/6.8.0.12267/videoeditor.dll 的 EncryptUtils::decrypt/encrypt/enable。
   调用方式移植自 aoguai/pyJianYingDraft 的 draft_crypto.py（方案源自 wenshui330/jy-draftc）。
   实测 6.8 的 DLL 可解密/回加密 5.9、11.7、12.0.8 写的密文；11.7 和 12.0.8 自带的 DLL
   直接调用时 decrypt 返回空（就是上面说的宿主校验），所以只有 6.8 这一份可用。
   它对很小的内容（实测 16 字节）加密后解不回，encrypt_bytes 的回环校验会直接报错而不落盘；
   真实草稿文件在 1 KB 以上，不受影响。

用法：
    python jy_crypto.py --dec <加密文件> <输出文件>   # 解密
    python jy_crypto.py --enc <明文JSON> <输出文件>   # 加密（带回环校验）
    python jy_crypto.py --info                       # 当前平台选用的后端
"""
import base64
import ctypes
import json
import os
import secrets
import sys

IS_WIN = sys.platform == "win32"

# ---- 纯 Python 实现：密文结构常量（libvideoeditor.dylib 里的 KeyIVMuxer 偏移表）----
MUX_OFFSETS = (0, 7, 20, 33, 40, 47, 59, 66, 76, 89, 99, 127)
_MUX_SKIP = frozenset(i for o in MUX_OFFSETS for i in range(o, o + 4))
MIN_CIPHER_LEN = max(_MUX_SKIP) + 1  # 131：剪映实现对更短的输入直接返回空
_TAG = 16
# 密钥/IV 块的字符表：剪映自己的实现只从 36 个字符 [0-9A-Ja-j] 里取（实测其写出的所有密文都如此），
# 而且剪映读取时先用 maybeEncrypted() 看首字符——不在 [0-9A-Ja-j] 里就当明文去解析，失败后退回 .bak。
# 所以这里必须用同一张字符表，否则约一半概率写出剪映 GUI 不认的密文（bun SDK 不做这个检查，会误判通过）。
_ALNUM = b"0123456789ABCDEFGHIJabcdefghij"


class CryptoError(RuntimeError):
    """加解密失败（文件不是剪映密文、内容太短或校验不通过）。"""


# ---------------------------------------------------------------- AES-GCM
try:  # 可选加速
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM as _AESGCM  # type: ignore
except Exception:  # noqa: BLE001 - 没装就用纯 Python
    _AESGCM = None


def _gcm_decrypt(key, iv, blob):
    """blob = 密文 ‖ 16 字节标签 → 明文 bytes。校验失败抛 CryptoError。"""
    if _AESGCM is not None:
        try:
            return _AESGCM(key).decrypt(iv, blob, None)
        except Exception as e:  # noqa: BLE001 - cryptography 抛 InvalidTag
            raise CryptoError("GCM 校验失败: %s" % e) from e
    ct, tag = blob[:-_TAG], blob[-_TAG:]
    plain, calc = _PureGCM.decrypt(key, iv, ct, tag)
    if calc != tag:
        raise CryptoError("GCM 校验失败")
    return plain


def _gcm_encrypt(key, iv, plain):
    """明文 → 密文 ‖ 16 字节标签。"""
    if _AESGCM is not None:
        return _AESGCM(key).encrypt(iv, plain, None)
    ct, tag = _PureGCM.encrypt(key, iv, plain)
    return ct + tag


class _PureGCM(object):
    """零依赖的 AES-256-GCM（加密/解密），仅依赖 Python 标准库。按 NIST 测试向量校对过。"""

    _SBOX = bytes.fromhex(
        "637c777bf26b6fc53001672bfed7ab76ca82c97dfa5947f0add4a2af9ca472c0"
        "b7fd9326363ff7cc34a5e5f171d8311504c723c31896059a071280e2eb27b275"
        "09832c1a1b6e5aa0523bd6b329e32f8453d100ed20fcb15b6acbbe394a4c58cf"
        "d0efaafb434d338545f9027f503c9fa851a3408f929d38f5bcb6da2110fff3d2"
        "cd0c13ec5f974417c4a77e3d645d197360814fdc222a908846eeb814de5e0bdb"
        "e0323a0a4906245cc2d3ac629195e479e7c8376d8dd54ea96c56f4ea657aae08"
        "ba78252e1ca6b4c6e8dd741f4bbd8b8a703eb5664803f60e613557b986c11d9e"
        "e1f8981169d98e949b1e87e9ce5528df8ca1890dbfe6426841992d0fb054bb16")

    def __init__(self, key):
        if len(key) not in (16, 24, 32):
            raise ValueError("AES 密钥长度须为 16/24/32 字节")
        self._w, self._nr = self._expand(key)
        self._h = int.from_bytes(self._block(b"\0" * 16), "big")
        self._tab = None  # GHASH 4 位查找表（按需）

    # ---- AES
    @classmethod
    def _expand(cls, key):
        nk = len(key) // 4
        nr = nk + 6
        sbox = cls._SBOX
        words = [list(key[4 * i:4 * i + 4]) for i in range(nk)]
        rcon = 1
        for i in range(nk, 4 * (nr + 1)):
            t = list(words[i - 1])
            if i % nk == 0:
                t = t[1:] + t[:1]
                t = [sbox[b] for b in t]
                t[0] ^= rcon
                rcon = ((rcon << 1) ^ 0x1B) & 0xFF if rcon & 0x80 else rcon << 1
            elif nk > 6 and i % nk == 4:
                t = [sbox[b] for b in t]
            words.append([a ^ b for a, b in zip(words[i - nk], t)])
        rk = [(w[0] << 24) | (w[1] << 16) | (w[2] << 8) | w[3] for w in words]
        return rk, nr

    def _block(self, block):
        # T 表：把 SubBytes+ShiftRows+MixColumns 合成 4 次查表（仅加密方向，CTR 模式够用）
        rk, nr = self._w, self._nr
        t0, t1, t2, t3 = _T0, _T1, _T2, _T3
        w = [(block[4 * c] << 24) | (block[4 * c + 1] << 16) | (block[4 * c + 2] << 8) | block[4 * c + 3] for c in range(4)]
        w[0] ^= rk[0]; w[1] ^= rk[1]; w[2] ^= rk[2]; w[3] ^= rk[3]
        for r in range(4, nr * 4, 4):
            a, b, c, d = w
            k = rk[r:r + 4]
            w[0] = t0[a >> 24] ^ t1[(b >> 16) & 255] ^ t2[(c >> 8) & 255] ^ t3[d & 255] ^ k[0]
            w[1] = t0[b >> 24] ^ t1[(c >> 16) & 255] ^ t2[(d >> 8) & 255] ^ t3[a & 255] ^ k[1]
            w[2] = t0[c >> 24] ^ t1[(d >> 16) & 255] ^ t2[(a >> 8) & 255] ^ t3[b & 255] ^ k[2]
            w[3] = t0[d >> 24] ^ t1[(a >> 16) & 255] ^ t2[(b >> 8) & 255] ^ t3[c & 255] ^ k[3]
        a, b, c, d = w
        k = rk[nr * 4:nr * 4 + 4]
        s = self._SBOX
        k0, k1, k2, k3 = k
        return bytes((
            s[a >> 24] ^ (k0 >> 24), s[(b >> 16) & 255] ^ ((k0 >> 16) & 255), s[(c >> 8) & 255] ^ ((k0 >> 8) & 255), s[d & 255] ^ (k0 & 255),
            s[b >> 24] ^ (k1 >> 24), s[(c >> 16) & 255] ^ ((k1 >> 16) & 255), s[(d >> 8) & 255] ^ ((k1 >> 8) & 255), s[a & 255] ^ (k1 & 255),
            s[c >> 24] ^ (k2 >> 24), s[(d >> 16) & 255] ^ ((k2 >> 16) & 255), s[(a >> 8) & 255] ^ ((k2 >> 8) & 255), s[b & 255] ^ (k2 & 255),
            s[d >> 24] ^ (k3 >> 24), s[(a >> 16) & 255] ^ ((k3 >> 16) & 255), s[(b >> 8) & 255] ^ ((k3 >> 8) & 255), s[c & 255] ^ (k3 & 255),
        ))

    def _ctr(self, counter, data):
        out = bytearray(len(data))
        mask = (1 << 128) - 1
        for i in range(0, len(data), 16):
            ks = self._block(counter.to_bytes(16, "big"))
            counter = (counter + 1) & mask
            chunk = data[i:i + 16]
            out[i:i + len(chunk)] = bytes(a ^ b for a, b in zip(chunk, ks))
        return bytes(out)

    # ---- GHASH
    @staticmethod
    def _gmul(x, y):
        r = 0xE1 << 120
        z = 0
        for i in range(127, -1, -1):
            if (y >> i) & 1:
                z ^= x
            x = (x >> 1) ^ r if x & 1 else x >> 1
        return z

    def _ghash(self, data):
        h = self._h
        if self._tab is None:
            tab = []
            for j in range(32):  # 32 个半字节位置
                shift = 4 * (31 - j)
                tab.append([self._gmul(h, n << shift) for n in range(16)])
            self._tab = tab
        tab = self._tab
        y = 0
        for i in range(0, len(data), 16):
            block = int.from_bytes(data[i:i + 16].ljust(16, b"\0"), "big") ^ y
            acc = 0
            for j in range(32):
                acc ^= tab[j][(block >> (4 * (31 - j))) & 0xF]
            y = acc
        return y

    def _j0(self, iv):
        if len(iv) == 12:
            return int.from_bytes(iv + b"\0\0\0\1", "big")
        pad = iv + b"\0" * ((16 - len(iv) % 16) % 16)
        return self._ghash(pad + b"\0" * 8 + (len(iv) * 8).to_bytes(8, "big"))

    def _tag(self, iv, aad, ct):
        s = self._ghash(aad + b"\0" * ((16 - len(aad) % 16) % 16)
                        + ct + b"\0" * ((16 - len(ct) % 16) % 16)
                        + (len(aad) * 8).to_bytes(8, "big") + (len(ct) * 8).to_bytes(8, "big"))
        j0 = self._j0(iv)
        return self._ctr(j0, s.to_bytes(16, "big"))

    @classmethod
    def encrypt(cls, key, iv, plain, aad=b""):
        g = cls(key)
        j0 = g._j0(iv)
        ct = g._ctr((j0 + 1) & ((1 << 128) - 1), plain)
        return ct, g._tag(iv, aad, ct)

    @classmethod
    def decrypt(cls, key, iv, ct, tag, aad=b""):
        g = cls(key)
        j0 = g._j0(iv)
        return g._ctr((j0 + 1) & ((1 << 128) - 1), ct), g._tag(iv, aad, ct)


def _make_t(sbox, sh):
    out = []
    for x in range(256):
        v = sbox[x]
        row = ((v << 1) ^ 0x1B) & 0xFF if v & 0x80 else v << 1
        word = (row << 24) | (v << 16) | (v << 8) | (row ^ v)
        out.append(((word >> sh) | (word << (32 - sh))) & 0xFFFFFFFF)  # 循环右移
    return tuple(out)


_T0 = _make_t(_PureGCM._SBOX, 0)
_T1 = _make_t(_PureGCM._SBOX, 8)
_T2 = _make_t(_PureGCM._SBOX, 16)
_T3 = _make_t(_PureGCM._SBOX, 24)


# ---------------------------------------------------------------- 纯 Python 后端
def _split_cipher(raw):
    """密文文本 → (key, iv, Base64 正文)。"""
    if len(raw) < MIN_CIPHER_LEN:
        raise CryptoError("密文太短（%d 字节），不是剪映草稿密文" % len(raw))
    key = b"".join(raw[o:o + 4] for o in MUX_OFFSETS[:8])
    iv = b"".join(raw[o:o + 4] for o in MUX_OFFSETS[8:])
    skip = _MUX_SKIP
    body = bytes(b for i, b in enumerate(raw) if i not in skip)
    try:
        blob = base64.b64decode(body, validate=True)
    except Exception as e:  # noqa: BLE001 - binascii.Error / ValueError
        raise CryptoError("不是剪映密文（Base64 解码失败）: %s" % e) from e
    return key, iv, blob


def _mux_cipher(body, key, iv):
    """Base64 正文 + 密钥/IV → 嵌入 KeyIVMuxer 块的密文文本（块按偏移顺序放入）。"""
    total = len(body) + len(_MUX_SKIP)
    if total < MIN_CIPHER_LEN:
        raise CryptoError("内容太短（%d 字节），剪映要求密文不少于 %d 字节" % (total, MIN_CIPHER_LEN))
    chunks = key + iv
    out = bytearray(total)
    bi = ci = 0
    skip = _MUX_SKIP
    for i in range(total):
        if i in skip:
            out[i] = chunks[ci]
            ci += 1
        else:
            out[i] = body[bi]
            bi += 1
    return bytes(out)


class PureCrypto(object):
    """纯 Python 后端：decrypt_bytes / encrypt_bytes，与 Windows DLL 后端同接口。"""

    backend = "pure-python"

    def decrypt_bytes(self, data):
        """密文 bytes -> 明文 bytes"""
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("need bytes")
        data = bytes(data)
        # 与剪映一致：开头 5 个字符里有 '{' 就当明文原样返回
        if b"{" in data[:5]:
            return data
        key, iv, blob = _split_cipher(data)
        if len(blob) < _TAG:
            raise CryptoError("密文数据不完整")
        return _gcm_decrypt(key, iv, blob)

    def encrypt_bytes(self, data):
        """明文 bytes -> 密文 bytes（自动带回环校验）"""
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("need bytes")
        data = bytes(data)
        key = bytes(secrets.choice(_ALNUM) for _ in range(32))
        iv = bytes(secrets.choice(_ALNUM) for _ in range(16))
        result = _mux_cipher(base64.b64encode(_gcm_encrypt(key, iv, data)), key, iv)
        back = self.decrypt_bytes(result)
        if back != data:
            raise CryptoError("回环校验失败: %d != %d" % (len(back), len(data)))
        return result


# ---------------------------------------------------------------- Windows DLL 后端（原方案）
# ---- DLL 查找顺序（顺序即优先级；可用环境变量 JY_CRYPTO_DLL 覆盖）----
# 1) 环境变量 JY_CRYPTO_DLL
# 2) 技能自带的 runtime/<版本>/（剪映 6.8.0.12267，实测可解密）
# 3) %LOCALAPPDATA%\JianyingPro\apps 里残留的旧版本
# 4) 常见安装目录里的各版本（11.7 起自带的 DLL 解密返回空，仅作兜底）
RUNTIME = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "runtime"))


def _dlls_in(folder):
    """folder 里及其一级子目录里以 videoeditor.dll 开头的文件（剪映会给文件名加哈希后缀）"""
    found = []
    if os.path.isdir(folder):
        for v in sorted(os.listdir(folder)):
            d = os.path.join(folder, v)
            if os.path.isdir(d):
                for n in sorted(os.listdir(d)):
                    if n.lower().startswith("videoeditor.dll"):
                        found.append(os.path.join(d, n))
            elif v.lower().startswith("videoeditor.dll"):
                found.append(d)
    return found


def find_dll():
    env = os.environ.get("JY_CRYPTO_DLL")
    if env and os.path.exists(env):
        return env
    candidates = _dlls_in(RUNTIME) + _dlls_in(os.path.expandvars(r"%LOCALAPPDATA%\JianyingPro\apps"))
    for root in (r"D:\Program Files (x86)\JianyingPro",):
        if os.path.isdir(root):
            for v in sorted(os.listdir(root), reverse=True):
                f = os.path.join(root, v, "videoeditor.dll")
                if os.path.exists(f):
                    candidates.append(f)
    for c in candidates:
        return c  # 自带运行库优先；没有时才用机器上残留的旧版
    raise RuntimeError("未找到 videoeditor.dll，请设置 JY_CRYPTO_DLL 环境变量")


# ---- 符号名（与 6.8/11.x 导出表核对一致）----
K_DECRYPT = (
    "?decrypt@EncryptUtils@lvve@@QEAA?AV?$basic_string@DU?$char_traits@D@std@@"
    "V?$allocator@D@2@@std@@AEBV34@0AEA_N@Z"
)
K_ENCRYPT = (
    "?encrypt@EncryptUtils@lvve@@QEAA?AV?$basic_string@DU?$char_traits@D@std@@"
    "V?$allocator@D@2@@std@@AEBV34@@Z"
)
K_ENABLE = "?enable@EncryptUtils@lvve@@QEAAX_N@Z"

_WINFUNCTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR = 0x00000100
LOAD_LIBRARY_SEARCH_SYSTEM32 = 0x00000800


class MsvcStringData(ctypes.Union):
    _fields_ = [("small", ctypes.c_char * 16), ("ptr", ctypes.c_void_p)]


class MsvcString(ctypes.Structure):
    _fields_ = [
        ("data", MsvcStringData),
        ("size", ctypes.c_ulonglong),
        ("capacity", ctypes.c_ulonglong),
    ]


class MsvcStringArg(object):
    """把 bytes 包装成 MSVC std::string 实参；长串底层缓冲需保持存活。"""

    def __init__(self, data):
        if not isinstance(data, bytes):
            raise TypeError("need bytes")
        self._buffer = None
        self.value = MsvcString()
        self.value.size = len(data)
        if len(data) < 16:
            self.value.capacity = 15
            ctypes.memset(ctypes.addressof(self.value.data), 0, 16)
            if data:
                ctypes.memmove(ctypes.addressof(self.value.data), data, len(data))
            return
        self._buffer = ctypes.create_string_buffer(data)
        self.value.capacity = len(data)
        self.value.data.ptr = ctypes.cast(self._buffer, ctypes.c_void_p).value


def _take_msvc_string(value):
    size = int(value.size)
    if size > (1 << 32):
        raise RuntimeError("异常的字符串长度: %d" % size)
    if value.capacity < 16:
        return ctypes.string_at(ctypes.addressof(value.data), size)
    if not value.data.ptr:
        raise RuntimeError("堆指针为空")
    return ctypes.string_at(value.data.ptr, size)


class DllCrypto(object):
    """进程内直调 Windows 的 videoeditor.dll（ABI 不匹配可能崩进程，重要批量任务建议子进程隔离）。"""

    backend = "videoeditor.dll"

    def __init__(self):
        if not IS_WIN or ctypes.sizeof(ctypes.c_void_p) != 8:
            raise RuntimeError("DLL 后端仅支持 Windows 64 位 Python")
        dll_path = find_dll()
        self.dll_dir = os.path.dirname(dll_path)
        old_path = os.environ.get("PATH", "")
        os.environ["PATH"] = self.dll_dir + os.pathsep + old_path
        cookie = None
        if hasattr(os, "add_dll_directory"):
            cookie = os.add_dll_directory(self.dll_dir)
        old_cwd = os.getcwd()
        try:
            os.chdir(self.dll_dir)
            flags = LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32
            try:
                self._dll = ctypes.WinDLL(dll_path, winmode=flags, use_last_error=True)
            except TypeError:
                self._dll = ctypes.WinDLL(dll_path, use_last_error=True)
        finally:
            os.chdir(old_cwd)
            os.environ["PATH"] = old_path
            if cookie:
                cookie.close()
        self._decrypt = self._bind(
            K_DECRYPT,
            _WINFUNCTYPE(
                ctypes.POINTER(MsvcString),
                ctypes.c_void_p,
                ctypes.POINTER(MsvcString),
                ctypes.POINTER(MsvcString),
                ctypes.POINTER(ctypes.c_bool),
            ),
        )
        self._encrypt = self._bind(
            K_ENCRYPT,
            _WINFUNCTYPE(
                ctypes.POINTER(MsvcString),
                ctypes.c_void_p,
                ctypes.POINTER(MsvcString),
            ),
        )
        self._enable = self._bind(
            K_ENABLE, _WINFUNCTYPE(None, ctypes.c_void_p, ctypes.c_bool)
        )

    def _bind(self, symbol, prototype):
        try:
            raw = self._dll[symbol]
        except AttributeError:
            raise RuntimeError("符号缺失: " + symbol)
        addr = ctypes.cast(raw, ctypes.c_void_p).value
        if not addr:
            raise RuntimeError("符号地址为空: " + symbol)
        return prototype(addr)

    def decrypt_bytes(self, data):
        """密文 bytes -> 明文 bytes"""
        in_arg = MsvcStringArg(data)
        param_arg = MsvcStringArg(b"{}")
        out = MsvcString()
        ok = ctypes.c_bool(False)
        self._decrypt(
            None,
            ctypes.byref(out),
            ctypes.byref(in_arg.value),
            ctypes.byref(param_arg.value),
            ctypes.byref(ok),
        )
        result = _take_msvc_string(out)
        if not ok.value or not result:
            raise RuntimeError(
                "decrypt 失败: ok=%s, output_len=%d" % (ok.value, len(result))
            )
        return result

    def encrypt_bytes(self, data):
        """明文 bytes -> 密文 bytes（自动带回环校验）"""
        self._enable(None, True)
        in_arg = MsvcStringArg(data)
        out = MsvcString()
        self._encrypt(None, ctypes.byref(out), ctypes.byref(in_arg.value))
        result = _take_msvc_string(out)
        if not result:
            raise RuntimeError("encrypt 失败: output_len=0")
        back = self.decrypt_bytes(result)
        if back != data:
            raise RuntimeError("回环校验失败: %d != %d" % (len(back), len(data)))
        return result


def JyCrypto():  # noqa: N802 - 保持与旧版 JyCrypto() 的调用方式一致
    """按平台选择后端：macOS 用纯 Python；Windows 优先 DLL（JY_CRYPTO=pure 可强制纯 Python），
    DLL 不可用时自动回退到纯 Python。"""
    want = os.environ.get("JY_CRYPTO", "").lower()
    if IS_WIN and want != "pure":
        try:
            return DllCrypto()
        except (RuntimeError, OSError):  # noqa: BLE001 - 没带运行库就走纯 Python
            if os.environ.get("JY_CRYPTO_DLL") or want == "dll":
                raise
    return PureCrypto()


def is_encrypted_file(path):
    """剪映草稿文件是否为密文（首字节非 '{'）"""
    with open(path, "rb") as f:
        return f.read(1) != b"{"


def main():
    args = sys.argv[1:]
    if args[:1] == ["--info"]:
        c = JyCrypto()
        print("后端: %s%s" % (c.backend, "（cryptography 加速）" if _AESGCM is not None and c.backend == "pure-python" else ""))
        return 0
    if len(args) < 3 or args[0] not in ("--dec", "--enc"):
        print(__doc__)
        return 2
    mode, src, dst = args[0], args[1], args[2]
    crypto = JyCrypto()
    data = open(src, "rb").read()
    if mode == "--dec":
        out = crypto.decrypt_bytes(data)
        try:
            json.loads(out.decode("utf-8"))
            note = "（JSON 解析通过）"
        except Exception as e:
            note = "（警告：JSON 解析失败 %s）" % e
    else:
        json.loads(data.decode("utf-8"))
        out = crypto.encrypt_bytes(data)
        note = "（回环校验通过）"
    with open(dst, "wb") as f:
        f.write(out)
    print("ok %s -> %s %d字节 %s" % (src, dst, len(out), note))
    return 0


if __name__ == "__main__":
    sys.exit(main())
