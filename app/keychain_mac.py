"""macOS 的登录信息加密：借用系统钥匙串（Keychain）里的通用密码条目。

为什么要这么绕：Windows 上可以用 DPAPI（一个 API 就完事），macOS 上等价的东西只有 Security.framework。
这里不引入 pyobjc / cryptography，直接调系统自带的 /usr/bin/security 命令：
- 写：每次写入生成一个唯一 token 的新条目，不做 -U 原地更新
  （-U 在条目由其他进程/旧签名创建时会弹「请输入钥匙串密码」授权框，阻塞界面）；
- 读：security find-generic-password -w，按文件里保存的 token 读取；
- 删：security delete-generic-password，best-effort 清理旧条目。

数据本身先 base64（钥匙串里存的是文本），超过命令行长度上限时按 30KB 分块存成
`<token>.0`、`<token>.1`……再存一个 `<token>.n` 记录块数。
同一台机器、同一个用户才能读；换用户 / 换机器解不开，行为和 Windows 的 DPAPI 一致。
"""
import base64
import hashlib
import os
import secrets
import subprocess
import sys

SERVICE = 'VideoDownloader.App'
_SECURITY = '/usr/bin/security'
_CHUNK = 30000              # 单个命令行参数的字符数（远小于 ARG_MAX，留足余量）


def available():
    """钥匙串能不能用：系统里有 security 命令，并且当前不是测试沙箱环境。

    测试沙箱会设置 APPDATA 或 VD_TEST_SANDBOX（见 tools/testkit.py 与 tools/agent_tests）；此时不碰真实登录钥匙串，
    避免自动化测试在用户电脑上弹钥匙串授权框。正常启动（无 APPDATA）使用真实钥匙串。
    """
    if sys.platform != 'darwin' or not _security_exists():
        return False
    if (os.environ.get('VD_TEST_SANDBOX') or '').strip() == '1':
        return False
    if (os.environ.get('APPDATA') or '').strip():
        return False
    return True


def _security_exists():
    return os.path.isfile(_SECURITY) and os.access(_SECURITY, os.X_OK)


def _account(ident):
    """旧版按文件路径生成的固定 account（仅用于兼容早先版本的钥匙串条目）。"""
    raw = str(ident or '').encode('utf-8', 'replace')
    return base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).decode('ascii').rstrip('=')[:43]


def _run(args, timeout=10):
    try:
        return subprocess.run([_SECURITY] + args, capture_output=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        raise OSError(f'钥匙串不可用：{e}') from None


def _add(account, value):
    # 只新建，不用 -U：更新旧条目会触发系统钥匙串密码授权框。
    r = _run(['add-generic-password', '-s', SERVICE, '-a', account, '-w', value,
              '-T', _SECURITY])
    if r.returncode != 0:
        msg = (r.stderr or b'').decode('utf-8', 'replace').strip()
        raise OSError(f'保存到钥匙串失败：{msg or r.returncode}')


def _get(account):
    r = _run(['find-generic-password', '-s', SERVICE, '-a', account, '-w'])
    if r.returncode == 44:                  # errSecItemNotFound
        return None
    if r.returncode != 0:
        msg = (r.stderr or b'').decode('utf-8', 'replace').strip()
        raise OSError(f'从钥匙串读取失败：{msg or r.returncode}')
    return (r.stdout or b'').decode('utf-8', 'replace').rstrip('\n')


def _delete(account):
    _run(['delete-generic-password', '-s', SERVICE, '-a', account], timeout=5)


def protect(data, ident=''):
    """保存到系统钥匙串。返回 4 字节标记 + 新建条目的 token（写入磁盘的内容不含明文）。"""
    b64 = base64.b64encode(bytes(data)).decode('ascii')
    token = secrets.token_urlsafe(18)
    chunks = [b64[i:i + _CHUNK] for i in range(0, len(b64), _CHUNK)] or ['']
    for i, chunk in enumerate(chunks):
        _add(f'{token}.{i}', chunk)
    _add(f'{token}.n', str(len(chunks)))
    return b'VDSK' + token.encode('ascii')


def _token_of(blob):
    """从 protect() 或 secure_store 包装后的 blob 中解析 token。"""
    body = bytes(blob)
    if body.startswith(b'VDS1'):
        body = body[4:]
    if not body.startswith(b'VDSK'):
        return ''
    return body[4:].decode('ascii', 'ignore')


def unprotect(blob, ident=''):
    body = bytes(blob)
    if body.startswith(b'VDS1'):
        body = body[4:]
    if not body.startswith(b'VDSK'):
        raise OSError('不是钥匙串加密的登录信息')
    token = body[4:].decode('ascii', 'ignore')
    if token:
        count_text = _get(f'{token}.n')
        if count_text is None:
            raise OSError('钥匙串里没有这条登录信息（可能换了电脑或换了系统用户）')
        count = int(count_text or '0')
        parts = []
        for i in range(max(1, count)):
            chunk = _get(f'{token}.{i}')
            if chunk is None:
                raise OSError('钥匙串里的登录信息不完整')
            parts.append(chunk)
        return base64.b64decode(''.join(parts))
    # 兼容旧版本：body 只有 b'VDSK'，按文件路径 hash 找条目
    account = _account(ident)
    count_text = _get(f'{account}.n')
    if count_text is None:
        one = _get(account)
        if one is None:
            raise OSError('钥匙串里没有这条登录信息（可能换了电脑或换了系统用户）')
        return base64.b64decode(one)
    count = int(count_text or '0')
    parts = []
    for i in range(max(1, count)):
        chunk = _get(f'{account}.{i}')
        if chunk is None:
            raise OSError('钥匙串里的登录信息不完整')
        parts.append(chunk)
    return base64.b64decode(''.join(parts))


def _forget_token(token):
    if not token:
        return
    try:
        count_text = _get(f'{token}.n')
        count = int(count_text or '0') if count_text else 1
        for i in range(max(1, count)):
            _delete(f'{token}.{i}')
        _delete(f'{token}.n')
    except (OSError, ValueError):
        pass


def forget_blob(blob):
    """清理旧版本文件里记录的 token 对应的钥匙串条目。"""
    _forget_token(_token_of(blob))


def forget(ident=''):
    """删除钥匙串里的条目（文件被删除时调用）。"""
    if isinstance(ident, (bytes, bytearray)):
        token = _token_of(ident)
        if token:
            _forget_token(token)
            return
    account = _account(ident)
    count_text = _get(f'{account}.n')
    if count_text is not None:
        try:
            for i in range(max(1, int(count_text or '0'))):
                _delete(f'{account}.{i}')
        except (OSError, ValueError):
            pass
        _delete(f'{account}.n')
    else:
        _delete(account)
