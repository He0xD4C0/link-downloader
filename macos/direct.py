"""Direct HTTP(S) file download, no credentials or automatic execution (GPL-3.0)."""
import os
from pathlib import Path
import re
import tempfile
import urllib.parse
import urllib.request


class Cancelled(Exception):
    pass


def validate_url(url):
    if not isinstance(url, str) or any(ord(ch) < 32 or ord(ch) == 127 for ch in url):
        raise ValueError('仅支持普通 HTTP / HTTPS 链接（不含控制字符、用户名或密码）')
    u = urllib.parse.urlsplit(url)
    if u.scheme not in ('https', 'http') or not u.hostname or u.username or u.password:
        raise ValueError('仅支持普通 HTTP / HTTPS 链接（不含用户名或密码）')
    return url


def suggested_name(url):
    path = urllib.parse.urlsplit(validate_url(url)).path
    name = urllib.parse.unquote(path.rsplit('/', 1)[-1])
    name = re.sub(r'[\\/\x00-\x1f\x7f:]', '_', name).strip('. ')
    return name[:160] or 'download'


class HttpRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_url(newurl)
        if req.full_url.startswith('https:') and not newurl.startswith('https:'):
            raise ValueError('拒绝 HTTPS 降级重定向')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url, destination, progress=lambda done, total: None, cancelled=lambda: False):
    """Write only to a fresh temp file, then atomically publish without overwrite."""
    validate_url(url)
    dest = Path(destination).expanduser()
    if not dest.parent.is_dir():
        raise OSError('下载目录不存在')
    if os.path.lexists(dest):
        raise FileExistsError('目标已存在，请选择其他文件名')
    if cancelled():
        raise Cancelled()
    fd, temp = tempfile.mkstemp(prefix='.ldmac-', suffix='.part', dir=dest.parent)
    try:
        with os.fdopen(fd, 'wb') as f:
            request = urllib.request.Request(url, headers={'User-Agent': 'LinkDownloader-Mac/0.1',
                                                           'Accept-Encoding': 'identity'})
            with urllib.request.build_opener(HttpRedirect()).open(request, timeout=20) as response:
                size = response.headers.get('Content-Length')
                total = int(size) if size and size.isdecimal() else None
                done = 0
                while True:
                    if cancelled():
                        raise Cancelled()
                    chunk = response.read(64 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    progress(done, total)
                if total is not None and done != total:
                    raise OSError('下载长度不完整')
            f.flush()
            os.fsync(f.fileno())
        if cancelled():
            raise Cancelled()
        os.link(temp, dest)  # atomic no-overwrite; fail cleanly on unsupported filesystem
        return str(dest)
    finally:
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass
