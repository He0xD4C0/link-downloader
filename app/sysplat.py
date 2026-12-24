"""平台差异集中在这里（macOS 移植新增）。

这个文件只依赖标准库，不导入 Qt：config.py、core.py、danmaku.py 这些底层模块都会用它，
导入顺序不能出现环。

约定：
- 可执行文件名统一通过 exe('ffmpeg') 拼（Windows 带 .exe，macOS / Linux 不带）；config.exe_name 也复用它。
- 打开文件、在 Finder / 资源管理器里显示、移到回收站、系统通知都走这里。
- 数据目录、快捷键显示文字也走这里（Windows 的键盘是 Ctrl，macOS 是 Command / Control）。
"""
import ctypes
import ctypes.util
import os
import shutil
import signal
import subprocess
import sys
import time

IS_WIN = sys.platform == 'win32'
IS_MAC = sys.platform == 'darwin'
IS_LINUX = sys.platform.startswith('linux')

# 被 subprocess 启动时不弹控制台窗口（Windows）
_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if IS_WIN else 0

# 从 Finder / Dock 启动的 .app（PyInstaller 打包版）PATH 只有 /usr/bin:/bin:/usr/sbin:/sbin，
# 找不到 homebrew 装的 ffmpeg / node / deno。启动时把常见的安装位置补进去。
_EXTRA_PATH = ('/opt/homebrew/bin', '/opt/homebrew/sbin', '/usr/local/bin', '/opt/local/bin')


def ensure_path():
    if not (IS_MAC or IS_LINUX):
        return
    parts = [p for p in os.environ.get('PATH', '').split(os.pathsep) if p]
    add = [p for p in _EXTRA_PATH if os.path.isdir(p) and p not in parts]
    if add:
        os.environ['PATH'] = os.pathsep.join(add + parts)


ensure_path()


def exe(name):
    """程序文件名：Windows 带 .exe，其他系统不带（与 config.exe_name 保持一致）。

    使用 os.name 动态判断，便于测试里模拟 Windows / 非 Windows。
    """
    name = str(name)
    if os.name == 'nt':
        return name if name.lower().endswith('.exe') else name + '.exe'
    return name[:-4] if name.lower().endswith('.exe') else name


# ---------------------------------------------------------------- 目录
def data_root():
    """用户数据目录。

    - 环境变量 VD_DATA_DIR 可整体覆盖（测试、便携使用）。
    - 显式设置 APPDATA（便携、测试沙箱）时优先使用 %APPDATA%/VideoDownloader；
    - macOS 默认放在 ~/Library/Application Support/VideoDownloader（系统约定，备份会带上）；
    - Windows 默认 %APPDATA%/VideoDownloader（和旧版一致，升级不丢数据）；
    - Linux 使用 XDG_DATA_HOME/VideoDownloader。
    """
    override = (os.environ.get('VD_DATA_DIR') or '').strip()
    if override:
        return os.path.abspath(os.path.expanduser(override))
    if IS_WIN:
        return os.path.join(os.environ.get('APPDATA') or os.path.expanduser('~'), 'VideoDownloader')
    appdata = (os.environ.get('APPDATA') or '').strip()
    if appdata:
        return os.path.join(appdata, 'VideoDownloader')
    if IS_MAC:
        return os.path.join(os.path.expanduser('~/Library/Application Support'), 'VideoDownloader')
    base = os.environ.get('XDG_DATA_HOME') or os.path.join(os.path.expanduser('~'), '.local', 'share')
    return os.path.join(base, 'VideoDownloader')


def downloads_dir():
    return os.path.join(os.path.expanduser('~'), 'Downloads')


# ---------------------------------------------------------------- ffmpeg
def _ffmpeg_names():
    names = [exe('ffmpeg')]
    if not IS_WIN:
        names.append('ffmpeg.exe')
    return names


def find_ffmpeg_dir(roots):
    """在给定的几个目录（程序目录、_MEIPASS 等）下找自带 ffmpeg 的文件夹。

    找不到自带的就看系统 PATH（macOS 上一般是 homebrew 装的）。
    """
    for root in roots:
        if not root:
            continue
        for rel in ('ffmpeg', os.path.join('app', 'ffmpeg')):
            d = os.path.join(root, rel)
            for name in _ffmpeg_names():
                p = os.path.join(d, name)
                if os.path.isfile(p):
                    return d
    if not IS_WIN:
        ff = shutil.which('ffmpeg')
        fp = shutil.which('ffprobe')
        if ff:
            d = os.path.dirname(os.path.abspath(ff))
            if os.path.isfile(os.path.join(d, exe('ffprobe'))):
                return d
            if fp:
                return os.path.dirname(os.path.abspath(fp))
            return d
        if fp:
            return os.path.dirname(os.path.abspath(fp))
    return None


def ffmpeg_binary(ffmpeg_dir):
    if not ffmpeg_dir:
        return ''
    for name in _ffmpeg_names():
        p = os.path.join(ffmpeg_dir, name)
        if os.path.isfile(p):
            return p
    return ''


# ---------------------------------------------------------------- 打开 / 显示 / 回收站
def open_path(path):
    """用系统默认程序打开文件、文件夹或网址。返回是否成功。"""
    if not path:
        return False
    path = os.path.expanduser(str(path))
    try:
        if IS_WIN:
            os.startfile(path)                       # noqa: S606 - Windows 唯一正确的方式
        elif IS_MAC:
            subprocess.Popen(['open', path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, close_fds=True)
        else:
            subprocess.Popen(['xdg-open', path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, close_fds=True)
        return True
    except OSError:
        return False


def reveal_path(path):
    """在文件管理器里显示这个文件（选中它）。"""
    if not path:
        return False
    path = os.path.expanduser(str(path))
    try:
        if IS_WIN:
            subprocess.Popen(['explorer', '/select,', os.path.normpath(path)])
        elif IS_MAC:
            if os.path.exists(path):
                subprocess.Popen(['open', '-R', path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, close_fds=True)
            else:
                parent = os.path.dirname(path)
                while parent and not os.path.isdir(parent) and os.path.dirname(parent) != parent:
                    parent = os.path.dirname(parent)
                return open_path(parent) if parent and os.path.isdir(parent) else False
        else:
            subprocess.Popen(['xdg-open', os.path.dirname(path) or '.'])
        return True
    except OSError:
        return False


def trash_path(path):
    """移到回收站（可以恢复）；失败返回 False。不弹任何对话框。"""
    if not path or not os.path.exists(path):
        return False
    try:
        if IS_WIN:
            return _trash_win(path)
        if IS_MAC:
            return _trash_mac(path)
        # Linux：没有统一标准，退化为移动到 ~/.local/share/Trash/files
        base = os.path.expanduser('~/.local/share/Trash')
        files, info = os.path.join(base, 'files'), os.path.join(base, 'info')
        os.makedirs(files, exist_ok=True)
        os.makedirs(info, exist_ok=True)
        name = os.path.basename(path.rstrip(os.sep))
        dest = os.path.join(files, name)
        n = 1
        while os.path.exists(dest):
            root, ext = os.path.splitext(name)
            dest = os.path.join(files, f'{root}.{n}{ext}')
            n += 1
        shutil.move(path, dest)
        return True
    except Exception:  # noqa: BLE001 - 回收站失败不应该让下载流程出错
        return False


def _trash_win(path):
    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [('hwnd', ctypes.c_void_p), ('wFunc', ctypes.c_uint), ('pFrom', ctypes.c_wchar_p),
                    ('pTo', ctypes.c_wchar_p), ('fFlags', ctypes.c_uint16), ('fAnyOperationsAborted', ctypes.c_int),
                    ('hNameMappings', ctypes.c_void_p), ('lpszProgressTitle', ctypes.c_wchar_p)]

    # FO_DELETE=3；FOF_ALLOWUNDO|FOF_NOCONFIRMATION|FOF_SILENT|FOF_NOERRORUI
    op = SHFILEOPSTRUCTW(None, 3, os.path.abspath(path) + '\0', None, 0x40 | 0x10 | 0x4 | 0x400, 0, None, None)
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not os.path.exists(path)


def _trash_mac(path):
    """macOS 移到废纸篓：优先用 NSFileManager，失败时退回 Finder AppleScript。"""
    try:
        objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library('objc'))
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]

        def msg(obj, sel, *args):
            fn = objc.objc_msgSend
            fn.restype = ctypes.c_void_p
            fn.argtypes = [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_void_p] * len(args)
            return fn(obj, objc.sel_registerName(sel.encode()), *args)

        def nsstring(text):
            return msg(objc.objc_getClass(b'NSString'), 'stringWithUTF8String:',
                       ctypes.c_char_p(text.encode('utf-8')))

        url = msg(objc.objc_getClass(b'NSURL'), 'fileURLWithPath:', nsstring(os.path.abspath(path)))
        fm = msg(objc.objc_getClass(b'NSFileManager'), 'defaultManager')
        ok = msg(fm, 'trashItemAtURL:resultingItemURL:error:', url, None, None)
        if ok and not os.path.exists(path):
            return True
    except Exception:  # noqa: BLE001 - 退回 AppleScript
        pass
    try:
        quoted = os.path.abspath(path).replace('\\', '\\\\').replace('"', '\\"')
        script = f'tell application "Finder" to delete (POSIX file "{quoted}" as alias)'
        return subprocess.run(['osascript', '-e', script], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


# ---------------------------------------------------------------- 通知
_NOTIFY_SCRIPT = 'on run argv\ndisplay notification (item 2 of argv) with title (item 1 of argv)\nend run'


def notify(title, text=''):
    """系统通知。macOS 用 osascript（不依赖第三方包）；Windows 返回 False，由界面自己去弹托盘气泡。"""
    if not IS_MAC:
        return False
    try:
        subprocess.Popen(['osascript', '-e', _NOTIFY_SCRIPT, str(title), str(text)],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         close_fds=True)
        return True
    except OSError:
        return False


# ---------------------------------------------------------------- 进程
def kill_tree(pid, timeout=3.0):
    """结束一个进程和它的子进程。Windows 用 taskkill /T；macOS / Linux 靠进程组。"""
    if not pid:
        return
    if IS_WIN:
        try:
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(pid)], capture_output=True,
                           creationflags=_NO_WINDOW)
        except OSError:
            pass
        return

    def signal_group(sig):
        try:
            pgid = os.getpgid(pid)
            if pgid == pid:
                os.killpg(pgid, sig)
            else:
                os.kill(pid, sig)
            return True
        except (ProcessLookupError, PermissionError, OSError):
            return False

    if not signal_group(signal.SIGTERM):
        return
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        except PermissionError:
            pass
        time.sleep(0.05)
    signal_group(signal.SIGKILL)


# ---------------------------------------------------------------- 键盘
def key_label(seq):
    """把 'Ctrl+K' 这种设置里写的快捷键，变成这个平台上用户看到的写法。

    macOS：Ctrl → ⌘（Command），Alt → ⌥，Shift → ⇧；Windows 原样。
    """
    if not seq:
        return ''
    if not IS_MAC:
        return seq
    table = {'ctrl': '⌘', 'control': '⌘', 'cmd': '⌘', 'command': '⌘',
             'alt': '⌥', 'option': '⌥', 'opt': '⌥',
             'shift': '⇧', 'win': '⌘', 'meta': '⌘'}
    parts = [p.strip() for p in str(seq).replace(' ', '').split('+') if p.strip()]
    out = ''
    for p in parts[:-1]:
        out += table.get(p.lower(), p)
    return out + parts[-1].upper() if parts else ''


def hotkey_label(seq):
    """全局快捷键的写法：macOS 上 ctrl 是真正的 Control 键（⌃），alt 是 Option（⌥）。"""
    if not seq:
        return ''
    if not IS_MAC:
        return seq
    table = {'ctrl': '⌃', 'control': '⌃', 'alt': '⌥', 'option': '⌥', 'opt': '⌥',
             'shift': '⇧', 'win': '⌘', 'cmd': '⌘', 'command': '⌘', 'meta': '⌘'}
    parts = [p.strip() for p in str(seq).replace(' ', '').split('+') if p.strip()]
    if len(parts) < 2:
        return seq
    out = ''.join(table.get(p.lower(), p) for p in parts[:-1])
    return out + parts[-1].upper()


def hotkey_hint():
    """设置里「全局快捷键」那一行的举例和格式说明。"""
    if IS_MAC:
        return ('例如 Ctrl+Alt+D（显示为 ⌃⌥D）',
                '格式不对：需要 Control / Option / Shift / Command + 字母、数字或 F1~F12，例如 Ctrl+Alt+D')
    return ('例如 Ctrl+Alt+D',
            '格式不对：需要 Ctrl / Alt / Win + 字母、数字或 F1~F12，例如 Ctrl+Alt+D')
