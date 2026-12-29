"""临时无窗口网页进程（Windows / macOS）。只通过继承的匿名管道通信，不连接已有浏览器。

解析进程每次起一个隔离 profile 的 headless Chrome/Edge，用匿名管道说 CDP。
隔离的是浏览器进程和资料，不碰用户日常浏览器；请求只能去调用方给的 hosts 或代理。
"""
import base64
import contextlib
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from pathlib import Path

from .network import NETWORK, Network
from .proxy import Route
from .runtime import NO_WINDOW, Problem, check_local

UNAVAILABLE = '本机无窗口网页组件未能完成加载。请检查 Chrome 或 Edge 能否正常使用。'
TIMEOUT = '抖音作品页在时限内没有返回对应作品。普通浏览器可能正常播放，请稍后再试。'
MAX_MESSAGE = 8 * 1024 * 1024
PROFILE = 'public-page-'


def installed():
    """找本机可用的 Chrome/Edge 主程序，并返回绝对路径。"""
    if os.name == 'nt':
        for rel in ('Google/Chrome/Application/chrome.exe', 'Microsoft/Edge/Application/msedge.exe'):
            for root in ('ProgramFiles', 'ProgramFiles(x86)'):
                if root in os.environ:
                    exe = Path(os.environ[root]) / rel
                    if exe.is_file():
                        return check_local(exe)
        return None
    if sys.platform == 'darwin':
        for app, binary in (('Google Chrome', 'Google Chrome'),
                            ('Microsoft Edge', 'Microsoft Edge'),
                            ('Brave Browser', 'Brave Browser')):
            for root in ('/Applications', os.path.expanduser('~/Applications')):
                exe = Path(root) / f'{app}.app' / 'Contents' / 'MacOS' / binary
                # 系统浏览器主二进制自身带多个硬链接；只校验路径父目录并拒绝符号链接本身。
                if not exe.is_symlink() and exe.is_file() and os.access(exe, os.X_OK):
                    check_local(exe.parent)
                    return exe
        return None
    return None


def directive(proxy):
    """PAC 里的写法。这两种代理浏览器没法不弹窗地使用。"""
    if proxy.user or proxy.password or proxy.kind == 'socks4':
        raise Problem('proxy', '抖音网页组件用不了带密码的代理和 SOCKS4 代理，请换成不带密码的 http:// 或 socks5:// 代理。')
    host = f'[{proxy.host}]' if ':' in proxy.host else proxy.host
    return f"{'PROXY' if proxy.kind == 'http' else 'SOCKS5'} {host}:{proxy.port}"


def destinations(hosts, route):
    """名单里的主机直连时钉住核对过的地址，走代理时由 PAC 指路。名单之外的不解析，也连不出去。"""
    table, rules = {}, []
    for host in sorted(hosts):
        if proxy := route.proxy('https', host):
            Network.check_name(host, 443)
            table[host] = directive(proxy)
            rules.append('EXCLUDE ' + proxy.host)
            continue
        try:
            ips = [a[4][0] for a in Network.resolve(host, 443)]
        except OSError:
            continue
        if ips:
            table[host] = 'DIRECT'
            rules.append(f"MAP {host} {next((ip for ip in ips if ':' not in ip), f'[{ips[0]}]')}")
    if not table:
        raise Problem('network', NETWORK)
    resolver = '--host-resolver-rules=' + ', '.join([*dict.fromkeys(rules), 'MAP * ~NOTFOUND'])
    if set(table.values()) == {'DIRECT'}:
        return [resolver, '--proxy-server=http://blocked.invalid:9',
                '--proxy-bypass-list=<-loopback>;' + ';'.join(f'https://{host}:443' for host in table)]
    pac = ('function FindProxyForURL(url, host) { var to = ' + json.dumps(table)
           + '; return url.indexOf("https://") == 0 && to[host] || "PROXY blocked.invalid:9"; }')
    return [resolver, '--proxy-pac-url=data:application/x-ns-proxy-autoconfig;base64,'
            + base64.b64encode(pac.encode()).decode()]


def launch(exe, directory, routing):
    # 给浏览器的启动参数没有网址、个人资料或账号。实际导航只在拦截规则准备好后发出。
    args = [os.fspath(exe), '--headless=new', '--incognito', '--mute-audio', '--disable-extensions', '--disable-sync',
            '--disable-background-networking', '--disable-background-mode', '--disable-component-update',
            '--disable-default-apps', '--no-first-run', '--no-default-browser-check', '--no-pings',
            '--disable-quic', '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
            '--remote-debugging-pipe', f'--user-data-dir={directory}', *routing]
    if sys.platform == 'darwin':
        # 临时无头 profile 不保存任何登录状态；让 Chromium 用内存模拟钥匙串做加密初始化，
        # 避免在自动化测试或后台抓取时向用户登录钥匙串弹授权框。
        args.append('--use-mock-keychain')
    if os.name == 'nt':
        return launch_windows(exe, directory, routing, args)
    # POSIX（macOS / Linux）：Chrome 在 POSIX 上约定 --remote-debugging-pipe 固定读写 fd 3/4，
    # 不是 Windows 上的 --remote-debugging-io-pipes=... 参数。用 /bin/sh 把继承的管道端 dup 到 3/4，
    # 并在 exec 前关闭原始 fd，避免子进程多持有写端导致父进程关闭后收不到 EOF。
    # os.pipe() 一般不会给出 3/4（0/1/2 已占用），但调用方若恰好关闭过标准流，要避开冲突。
    incoming, write = _pipe_outside_stdio()
    read, outgoing = _pipe_outside_stdio()
    script = ('i=$1; o=$2; shift 2; '
              'exec 3<&"$i" 4>&"$o"; '
              'if [ "$i" != 3 ]; then eval "exec $i<&-"; fi; '
              'if [ "$o" != 4 ]; then eval "exec $o>&-"; fi; '
              'exec "$@"')
    # 在本函数里直接分配，不再用 ExitStack 以免异常时泄漏父进程仍要使用的 write/read。
    try:
        cmd = ['/bin/sh', '-c', script, 'sh', str(incoming), str(outgoing), *args, 'about:blank']
        proc = subprocess.Popen(cmd, pass_fds=(incoming, outgoing), close_fds=True, cwd=directory,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except BaseException:
        os.close(incoming); os.close(write); os.close(read); os.close(outgoing)
        raise
    else:
        os.close(incoming); os.close(outgoing)
        return proc, read, write


def _pipe_outside_stdio():
    """建一对管道；若系统分配到了 Chrome 约定使用的 fd 3/4，就改到更高 fd 并关掉临时 fd。"""
    fd_in, fd_out = os.pipe()
    if 3 in (fd_in, fd_out) or 4 in (fd_in, fd_out):
        # 极端情况下（闭过 stdio）dup 到 5/6，再关闭原来的 3/4，保证子进程只看到管道在 3/4。
        import fcntl
        new_in, new_out = fcntl.fcntl(fd_in, fcntl.F_DUPFD, 5), fcntl.fcntl(fd_out, fcntl.F_DUPFD, 5)
        os.close(fd_in); os.close(fd_out)
        return new_in, new_out
    return fd_in, fd_out


def launch_windows(exe, directory, routing, args):
    """Windows 上用继承句柄 + --remote-debugging-io-pipes；保留原来的子进程白名单约束。"""
    import msvcrt

    with contextlib.ExitStack() as child, contextlib.ExitStack() as parent:
        incoming, write = os.pipe()
        child.callback(os.close, incoming)
        parent.callback(os.close, write)
        read, outgoing = os.pipe()
        child.callback(os.close, outgoing)
        parent.callback(os.close, read)
        handles = [msvcrt.get_osfhandle(fd) for fd in (incoming, outgoing)]
        # 解析进程一次只启动一个页面。子进程继承白名单由 Windows 显式限制。
        for handle in handles:
            os.set_handle_inheritable(handle, True)
        info = subprocess.STARTUPINFO()
        info.lpAttributeList = {'handle_list': handles}
        args += ['--remote-debugging-io-pipes=' + ','.join(map(str, handles)), 'about:blank']
        proc = subprocess.Popen(args, close_fds=True, cwd=directory, creationflags=NO_WINDOW, startupinfo=info,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        parent.pop_all()
        return proc, read, write


class Channel:
    """只消费当前页面事件。请求有统一截止时间，缓存和协议消息都有上限。"""

    def __init__(self, exe, directory, routing, end):
        self.end = end
        self.serial = 0
        self.session = None
        self.pending = deque()
        self.messages = queue.Queue(maxsize=384)
        self.failed = threading.Event()
        self.process, self.read, self.write = launch(exe, directory, routing)
        self.pump = threading.Thread(target=self._receive, daemon=True)
        try:
            self.pump.start()
        except RuntimeError:
            os.close(self.read)
            os.close(self.write)
            self.process.kill()
            self.process.wait(timeout=3)
            raise Problem('browser', UNAVAILABLE) from None

    def _receive(self):
        buffer = bytearray()
        try:
            while chunk := os.read(self.read, 65536):
                buffer.extend(chunk)
                if len(buffer) > MAX_MESSAGE:
                    return
                while (i := buffer.find(0)) >= 0:
                    doc = json.loads(buffer[:i])
                    del buffer[:i+1]
                    if not isinstance(doc, dict):
                        return
                    if 'id' in doc or doc.get('method') in ('Fetch.requestPaused', 'Page.javascriptDialogOpening'):
                        self.messages.put_nowait(doc)
        except (OSError, ValueError, RecursionError, queue.Full):
            pass
        finally:
            os.close(self.read)
            self.failed.set()
            with contextlib.suppress(queue.Full):
                self.messages.put_nowait(None)

    def message(self):
        left = self.end - time.monotonic()
        if left > 0:
            try:
                message = self.messages.get(timeout=left)
            except queue.Empty:
                pass
            else:
                if message is None or self.failed.is_set():
                    raise Problem('browser', UNAVAILABLE)
                return message
        raise Problem('timeout', TIMEOUT)

    def send(self, method, **params):
        self.serial += 1
        doc = dict(id=self.serial, method=method, params=params)
        if self.session and method.split('.')[0] not in ('Browser', 'Target'):
            doc['sessionId'] = self.session
        data = json.dumps(doc, separators=(',', ':')).encode() + b'\0'
        if os.write(self.write, data) != len(data):
            raise Problem('browser', UNAVAILABLE)
        return self.serial

    def call(self, method, **params):
        rid = self.send(method, **params)
        while True:
            doc = self.message()
            if doc.get('id') == rid:
                if 'error' in doc:
                    raise Problem('browser', UNAVAILABLE)
                return doc['result']
            if 'method' in doc:
                if len(self.pending) >= 256:
                    raise Problem('browser', UNAVAILABLE)
                self.pending.append(doc)

    def requests(self, url):
        self.call('Browser.setDownloadBehavior', behavior='deny')
        target = self.call('Target.createTarget', url='about:blank')['targetId']
        self.session = self.call('Target.attachToTarget', targetId=target, flatten=True)['sessionId']
        self.call('Page.enable')
        frame = self.call('Page.getFrameTree')['frameTree']['frame']['id']
        self.call('Network.setBypassServiceWorker', bypass=True)
        self.call('Fetch.enable', patterns=[dict(urlPattern='*', requestStage='Request')])
        self.send('Page.navigate', url=url)
        while True:
            doc = self.pending.popleft() if self.pending else self.message()
            if doc.get('sessionId') != self.session:
                continue
            if doc.get('method') == 'Page.javascriptDialogOpening':
                raise Problem('browser_check', '抖音网页要求交互，已停止。请本人在网站检查。')
            if doc.get('method') == 'Fetch.requestPaused':
                event = doc['params']
                if event.get('frameId') == frame:
                    yield event
                else:
                    self.send('Fetch.failRequest', requestId=event['requestId'], errorReason='BlockedByClient')

    def close(self):
        if self.process.poll() is None:
            with contextlib.suppress(OSError, Problem):
                self.send('Browser.close')
        os.close(self.write)
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=3)
        self.pump.join(timeout=1)


@contextlib.contextmanager
def open_page(runtime, executable, hosts):
    end = time.monotonic() + 23
    routing = destinations(hosts, Route(runtime.desktop))
    base = check_local(runtime.home/'isolated')
    base.mkdir(parents=True, exist_ok=True)
    for old in base.glob(PROFILE + '*'):
        # AI 工具关掉时会连带结束正在开网页的进程，来不及删。一次最多用二十几秒，放了十分钟的就是没人要的。
        with contextlib.suppress(OSError, Problem):
            if check_local(old).stat().st_mtime < time.time() - 600:
                shutil.rmtree(old, ignore_errors=True)
    try:
        with tempfile.TemporaryDirectory(dir=base, prefix=PROFILE) as folder:
            directory = check_local(Path(folder))
            if directory.resolve().parent != base.resolve():
                raise Problem('unsafe_path', UNAVAILABLE)
            with contextlib.closing(Channel(executable, directory, routing, end)) as channel:
                yield channel
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError):
        raise Problem('browser', UNAVAILABLE) from None
