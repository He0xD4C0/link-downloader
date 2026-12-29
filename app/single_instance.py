"""单实例锁及唤醒通知；进程退出后由系统自动释放。

- Windows：命名 Mutex + Event（原来的做法，和旧版互相认得出）。
- macOS / Linux：运行时目录下的锁文件用 flock 上锁（进程怎么退出都会自动释放），
  主实例在 127.0.0.1 的随机端口上听一个小 TCP 服务，端口写在 port 文件；
  第二次启动的进程连上去说一句 activate 就退出，主实例把窗口弹到前面。
  AI 助手的「软件开没开 / 请软件接手下载」也用同一把锁和请求文件实现，对应 Windows 的 ai_event。
  macOS 的运行时目录固定走 per-user 的 DARWIN_USER_TEMP_DIR（confstr），不依赖 TMPDIR：
  MCP 客户端会过滤环境变量，否则主程序（/var/folders/.../T）和 AI 子进程（/tmp）会找不到同一把锁。
"""
import ctypes
import errno
import hashlib
import os
import re
import socket
import sys
import tempfile
import threading

from ctypes import wintypes


def _norm_path(path):
    text = os.path.abspath(os.path.expanduser(str(path)))
    try:
        text = os.path.realpath(text)
    except OSError:
        pass
    return os.path.normcase(text)


def is_standard(folder):
    """数据目录是不是系统默认的用户数据目录。用环境变量把 APPDATA 指到别处（便携使用、测试）时不是。"""
    if sys.platform == 'win32':
        try:
            buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
            ctypes.windll.shell32.SHGetFolderPathW(None, 0x001a, None, 0, buf)       # CSIDL_APPDATA
            standard = os.path.join(buf.value, 'VideoDownloader')
        except Exception:  # noqa: BLE001
            return True
        return not buf.value or _norm_path(folder) == _norm_path(standard)
    if sys.platform == 'darwin':
        from . import sysplat
        if (os.environ.get('APPDATA') or '').strip() or (os.environ.get('VD_DATA_DIR') or '').strip():
            standard = os.path.join(os.path.expanduser('~/Library/Application Support'), 'VideoDownloader')
        else:
            standard = sysplat.data_root()
        return _norm_path(folder) == _norm_path(standard)
    return True


def name_for(folder):
    """锁的名字跟着数据目录走：同一份数据只能开一个软件。
    默认位置用固定的名字（和旧版本互相认得出），别的位置是另一份数据，可以和正常那份同时开。"""
    base = 'VideoDownloader.App'
    if is_standard(folder):
        return base
    return base + '.' + hashlib.sha1(_norm_path(folder).encode('utf-8')).hexdigest()[:12]


def default_name():
    from .config import DATA
    return name_for(DATA)


def ai_event(folder):
    """AI 助手靠这个系统通知看软件开没开（link_agent/desktop.py），开着就请软件接手下载"""
    return 'Local\\' + name_for(folder) + '.AiDownload'


def _android():
    return 'ANDROID_ARGUMENT' in os.environ or 'ANDROID_ROOT' in os.environ


# ---------------------------------------------------------------- POSIX 运行时文件
def _posix_temp_root():
    """POSIX 进程间稳定的临时根目录。

    macOS 上 TMPDIR 经常由父进程注入，但 MCP 客户端等外部宿主启动子进程时会过滤环境变量，
    丢掉 TMPDIR 后 tempfile.gettempdir() 回退到 /tmp，导致两个进程算出的锁文件路径不一致。
    macOS 的 confstr(_CS_DARWIN_USER_TEMP_DIR=65537) 返回系统分配给当前用户的 per-user
    临时目录（/var/folders/.../T），不受 TMPDIR 环境变量影响，主程序与 AI 子进程始终一致。
    """
    if sys.platform == 'darwin':
        try:
            libc = ctypes.CDLL('/usr/lib/libSystem.B.dylib')
            buf = ctypes.create_string_buffer(1024)
            # _CS_DARWIN_USER_TEMP_DIR = 65537；n == 0 或超长表示不可用
            n = libc.confstr(65537, buf, len(buf))
            if 0 < n <= len(buf):
                value = buf.value.decode('utf-8', 'replace').rstrip('\x00')
                if value and os.path.isdir(value):
                    return value
        except (OSError, AttributeError, ValueError):
            pass
    return tempfile.gettempdir()


def _posix_dir():
    """当前用户私有的运行时目录（0700），跨进程按 name 区分不同数据目录。"""
    uid = os.getuid() if hasattr(os, 'getuid') else hashlib.sha1(
        os.path.expanduser('~').encode('utf-8', 'replace')).hexdigest()[:12]
    folder = os.path.join(_posix_temp_root(), f'vd-instance-{uid}')
    os.makedirs(folder, mode=0o700, exist_ok=True)
    return folder


def _posix_paths(name):
    safe = re.sub(r'[^A-Za-z0-9._-]', '_', str(name))[:64]
    digest = hashlib.sha1(str(name).encode('utf-8', 'replace')).hexdigest()[:12]
    base = os.path.join(_posix_dir(), f'{safe}-{digest}')
    return base + '.lock', base + '.port', base + '.ai'


def peer_running(name):
    """POSIX：主实例是否还活着（持有排他 flock）。不创建锁文件，不干扰未运行的实例。"""
    if sys.platform == 'win32':
        return False
    lock_path, _port, _ai = _posix_paths(name)
    try:
        fd = os.open(lock_path, os.O_RDWR)
    except OSError:
        return False
    try:
        import fcntl
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if getattr(exc, 'errno', None) in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                return True
            return False
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


def request_ai(name):
    """POSIX：软件开着就写一个 AI 请求标志，返回是否已送达。"""
    if not peer_running(name):
        return False
    _lock_path, _port, ai_path = _posix_paths(name)
    try:
        with open(ai_path, 'a+b'):
            pass
        return True
    except OSError:
        return False


class SingleInstance:
    def __init__(self, name=None):
        name = name or default_name()
        self._name = name
        self._mutex = self._event = self._ai = None
        self._lockf = None
        self._server = None
        self._portfile = None
        self._aifile = None
        self._activated = threading.Event()
        self.primary = True
        if sys.platform == 'win32':
            self._init_windows(name)
        elif sys.platform == 'darwin' or (sys.platform.startswith('linux') and not _android()):
            self._init_posix(name)

    # ------------------------------------------------------------ Windows
    def _init_windows(self, name):
        self._kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        for name_, args, result in (
            ('CreateMutexW', [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR], wintypes.HANDLE),
            ('CreateEventW', [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR], wintypes.HANDLE),
            ('WaitForSingleObject', [wintypes.HANDLE, wintypes.DWORD], wintypes.DWORD),
            ('SetEvent', [wintypes.HANDLE], wintypes.BOOL),
            ('ReleaseMutex', [wintypes.HANDLE], wintypes.BOOL),
            ('CloseHandle', [wintypes.HANDLE], wintypes.BOOL),
        ):
            fn = getattr(self._kernel, name_)
            fn.argtypes, fn.restype = args, result
        try:
            # 先创建通知事件，保证主进程尚在初始化时也不会丢失唤醒请求。
            self._event = self._kernel.CreateEventW(None, False, False, 'Local\\' + name + '.Activate')
            if not self._event:
                raise ctypes.WinError(ctypes.get_last_error())
            self._mutex = self._kernel.CreateMutexW(None, False, 'Local\\' + name + '.Mutex')
            if not self._mutex:
                raise ctypes.WinError(ctypes.get_last_error())
            result = self._kernel.WaitForSingleObject(self._mutex, 0)
            if result == 0xFFFFFFFF:
                raise ctypes.WinError(ctypes.get_last_error())
            self.primary = result in (0, 0x80)  # 获得锁，或上一个进程异常退出
            if self.primary:        # 见 ai_event()。建不了不影响别的功能
                self._ai = self._kernel.CreateEventW(None, False, False, 'Local\\' + name + '.AiDownload')
            else:
                ctypes.windll.user32.AllowSetForegroundWindow(0xFFFFFFFF)
                if not self._kernel.SetEvent(self._event):
                    raise ctypes.WinError(ctypes.get_last_error())
        except Exception:
            self.close()
            raise

    # ------------------------------------------------------------ macOS / Linux
    def _init_posix(self, name):
        import fcntl
        lock_path, port_path, ai_path = _posix_paths(name)
        self._portfile, self._aifile = port_path, ai_path
        try:
            self._lockf = open(lock_path, 'a+b')
        except OSError:
            return
        try:
            fcntl.flock(self._lockf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.primary = True
        except OSError:
            self.primary = False
        if not self.primary:
            self._wake_existing()
            return
        # 主实例：清掉上一次留下的端口文件与未消费的 AI 请求（进程崩溃时来不及清）
        for path in (self._portfile, self._aifile):
            try:
                os.remove(path)
            except OSError:
                pass
        self._start_server()

    def _start_server(self):
        try:
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.bind(('127.0.0.1', 0))
            srv.listen(8)
            srv.settimeout(0.5)
        except OSError:
            return
        self._server = srv
        port = srv.getsockname()[1]
        try:
            tmp = self._portfile + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                f.write(str(port))
            os.replace(tmp, self._portfile)
        except OSError:
            pass

        def loop():
            while self._server is srv:
                try:
                    conn, _ = srv.accept()
                except socket.timeout:
                    continue
                except OSError:
                    return
                with conn:
                    try:
                        conn.settimeout(2)
                        if conn.recv(64).strip() == b'activate':
                            self._activated.set()
                    except OSError:
                        pass

        threading.Thread(target=loop, daemon=True, name='single-instance').start()

    def _wake_existing(self):
        try:
            with open(self._portfile, encoding='utf-8') as f:
                port = int(f.read().strip())
        except (OSError, ValueError):
            return
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=2) as s:
                s.sendall(b'activate\n')
        except OSError:
            pass

    def activation_requested(self):
        if self._event and self._kernel.WaitForSingleObject(self._event, 0) == 0:
            return True
        if self._activated.is_set():
            self._activated.clear()
            return True
        return False

    def ai_requested(self):
        if self._ai and self._kernel.WaitForSingleObject(self._ai, 0) == 0:
            return True
        if self._aifile and self.primary:
            try:
                os.remove(self._aifile)
                return True
            except OSError:
                return False
        return False

    def close(self):
        if self._ai:
            self._kernel.CloseHandle(self._ai)
            self._ai = None
        if self._mutex:
            if self.primary:
                self._kernel.ReleaseMutex(self._mutex)
            self._kernel.CloseHandle(self._mutex)
            self._mutex = None
        if self._event:
            self._kernel.CloseHandle(self._event)
            self._event = None
        if self._server is not None:
            srv, self._server = self._server, None
            try:
                srv.close()
            except OSError:
                pass
        if self.primary:
            for path in (self._portfile, self._aifile):
                if path:
                    try:
                        os.remove(path)
                    except OSError:
                        pass
        if self._lockf is not None:
            try:
                self._lockf.close()
            except OSError:
                pass
            self._lockf = None
