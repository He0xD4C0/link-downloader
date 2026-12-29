"""本机跨进程账本（AI 助手 agent.db）的加解密。

- Windows：沿用 DPAPI（与旧版本 agent.db 完全兼容，无需迁移）。
- macOS：系统钥匙串固定条目保管一份 32 字节主密钥（进程内缓存，避免每次写账本都访问钥匙串），
  账本内容用 AES-256-GCM 加密；测试沙箱使用固定派生密钥，不碰真实钥匙串，也不落明文。
- 其他非 Windows：使用本机生成的密钥文件（权限 0o600）+ AES-256-GCM。

密文格式：b'VDA1' + 12 字节 nonce + 密文 + 16 字节 GCM 标签。
Windows 分支保持旧的 DPAPI 格式，不带 VDA1 头。
"""
import base64
import hashlib
import os
import secrets
import sys
import threading

from . import secure_store

MAGIC = b'VDA1'
_KEY_ACCOUNT = 'agent.key.v1'
_key = None
_lock = threading.Lock()


def _aes():
    try:
        from Cryptodome.Cipher import AES
        return AES
    except ImportError:
        pass
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        return AESGCM
    except ImportError:
        raise OSError('缺少可用的加密组件（pycryptodomex / cryptography），无法读写本地任务') from None


def _encrypt(key, data):
    aes = _aes()
    if hasattr(aes, 'MODE_GCM'):
        cipher = aes.new(key, aes.MODE_GCM, nonce=os.urandom(12))
        encrypted, tag = cipher.encrypt_and_digest(data)
        return MAGIC + cipher.nonce + encrypted + tag
    nonce = os.urandom(12)
    return MAGIC + nonce + aes(key).encrypt(nonce, data, None)


def _decrypt(key, blob):
    body = blob[4:]
    if len(body) < 12 + 16:
        raise OSError('本地任务密文不完整')
    nonce, encrypted = body[:12], body[12:]
    aes = _aes()
    if hasattr(aes, 'MODE_GCM'):
        cipher = aes.new(key, aes.MODE_GCM, nonce=nonce)
        try:
            return cipher.decrypt_and_verify(encrypted[:-16], encrypted[-16:])
        except ValueError:
            raise OSError('本地任务密文校验失败') from None
    from cryptography.exceptions import InvalidTag
    try:
        return aes(key).decrypt(nonce, encrypted, None)
    except InvalidTag:
        raise OSError('本地任务密文校验失败') from None


def _keychain_key():
    """固定 Keychain 条目里的主密钥：只创建一次，后续只读；进程内缓存。"""
    from . import keychain_mac

    def read():
        text = keychain_mac._get(_KEY_ACCOUNT)
        return base64.b64decode(text) if text else None

    key = read()
    if key is None:
        candidate = secrets.token_bytes(32)
        try:
            keychain_mac._add(_KEY_ACCOUNT, base64.b64encode(candidate).decode('ascii'))
            key = candidate
        except OSError:
            # 另一个进程刚好先创建了同一条目：再读一次
            key = read()
    if not key or len(key) != 32:
        raise OSError('无法取得本机任务加密密钥')
    return key


def _file_key():
    from . import sysplat
    path = os.path.join(sysplat.data_root(), 'agent_key.bin')
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    lock = path + '.lock'
    with open(lock, 'a+b') as lockfile:
        if os.name != 'nt':
            import fcntl
            fcntl.flock(lockfile.fileno(), fcntl.LOCK_EX)
        try:
            if os.path.isfile(path):
                raw = open(path, 'rb').read()
                if len(raw) == 32:
                    return raw
            raw = secrets.token_bytes(32)
            tmp = path + f'.{os.getpid()}.tmp'
            with open(tmp, 'wb') as f:
                f.write(raw)
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
            return raw
        finally:
            if os.name != 'nt':
                import fcntl
                fcntl.flock(lockfile.fileno(), fcntl.LOCK_UN)


def _master_key():
    global _key
    if _key is not None:
        return _key
    with _lock:
        if _key is not None:
            return _key
        if (os.environ.get('VD_TEST_SANDBOX') or '').strip() == '1':
            key = hashlib.sha256(b'LinkDownloader-agent-sandbox-v1').digest()
        elif sys.platform == 'darwin':
            try:
                key = _keychain_key()
            except OSError:
                key = _file_key()
        else:
            key = _file_key()
        _key = key
        return key


def seal(data):
    if os.name == 'nt':
        return secure_store.dpapi(data, True)
    return _encrypt(_master_key(), bytes(data))


def unseal(blob):
    if os.name == 'nt':
        return secure_store.dpapi(blob, False)
    blob = bytes(blob)
    if not blob.startswith(MAGIC):
        raise OSError('不是本机任务密文')
    return _decrypt(_master_key(), blob)


def reset_cache():
    """测试辅助：清掉进程内缓存的主密钥。"""
    global _key
    with _lock:
        _key = None
