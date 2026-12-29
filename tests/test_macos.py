"""macOS 适配与完整桌面端回归测试（离线，不访问第三方网站、不写入真实钥匙串）。"""
import hashlib
import io
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

from app import config, danmaku, hotkey, pan, secure_store, sysplat, theme, runtime_update, browser
from app import keychain_mac, single_instance


class SysplatTests(unittest.TestCase):
    def test_exe_dynamic_os_name(self):
        with patch.object(os, 'name', 'nt'):
            self.assertEqual(sysplat.exe('ffmpeg'), 'ffmpeg.exe')
            self.assertEqual(sysplat.exe('ffmpeg.exe'), 'ffmpeg.exe')
        with patch.object(os, 'name', 'posix'):
            self.assertEqual(sysplat.exe('ffmpeg'), 'ffmpeg')
            self.assertEqual(sysplat.exe('ffmpeg.exe'), 'ffmpeg')

    def test_data_root_overrides(self):
        with tempfile.TemporaryDirectory() as d:
            with patch.dict(os.environ, {'VD_DATA_DIR': d}, clear=False):
                self.assertEqual(config.data_root(), os.path.abspath(d))
        with tempfile.TemporaryDirectory() as d:
            env = {k: v for k, v in os.environ.items() if k not in ('VD_DATA_DIR', 'APPDATA')}
            env['APPDATA'] = d
            with patch.dict(os.environ, env, clear=True), \
                    patch.object(sysplat, 'IS_MAC', True):
                self.assertEqual(config.data_root(), os.path.join(d, 'VideoDownloader'))

    def test_macos_default_data_root(self):
        env = {k: v for k, v in os.environ.items() if k not in ('VD_DATA_DIR', 'APPDATA')}
        with patch.dict(os.environ, env, clear=True), patch.object(sysplat, 'IS_MAC', True):
            self.assertEqual(config.data_root(),
                             os.path.join(os.path.expanduser('~/Library/Application Support'), 'VideoDownloader'))

    def test_ffmpeg_dir_bundled(self):
        with tempfile.TemporaryDirectory() as d:
            folder = pathlib.Path(d) / 'ffmpeg'
            folder.mkdir()
            for name in ('ffmpeg', 'ffprobe'):
                f = folder / name
                f.write_text('#!/bin/sh\n')
                f.chmod(0o755)
            with patch.object(config, 'ROOT', d), patch.object(os, 'name', 'posix'):
                self.assertEqual(config.ffmpeg_dir(), str(folder))

    def test_ffmpeg_dir_path_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ('ffmpeg', 'ffprobe'):
                f = pathlib.Path(d) / name
                f.write_text('#!/bin/sh\n')
                f.chmod(0o755)
            with patch.object(config, 'ROOT', tempfile.mkdtemp()), patch.object(sysplat, 'IS_WIN', False), \
                    patch.object(sysplat.shutil, 'which', side_effect=lambda n: os.path.join(d, n)):
                self.assertEqual(config.ffmpeg_dir(), d)

    def test_macos_labels(self):
        with patch.object(sysplat, 'IS_MAC', True):
            self.assertEqual(sysplat.key_label('Ctrl+K'), '⌘K')
            self.assertEqual(sysplat.hotkey_label('Ctrl+Alt+D'), '⌃⌥D')
            self.assertIn('Control', sysplat.hotkey_hint()[1])
        with patch.object(sysplat, 'IS_MAC', False):
            self.assertEqual(sysplat.key_label('Ctrl+K'), 'Ctrl+K')
            self.assertEqual(sysplat.hotkey_label('Ctrl+Alt+D'), 'Ctrl+Alt+D')

    def test_open_and_reveal_on_macos(self):
        calls = []
        with patch.object(sysplat, 'IS_MAC', True), \
                patch.object(sysplat.subprocess, 'Popen', side_effect=lambda cmd, **kw: calls.append(cmd)):
            self.assertTrue(sysplat.open_path('/tmp/a b.txt'))
            with tempfile.NamedTemporaryFile() as f:
                self.assertTrue(sysplat.reveal_path(f.name))
        self.assertEqual(calls[0], ['open', '/tmp/a b.txt'])
        self.assertEqual(calls[1][:2], ['open', '-R'])


class PlatformModuleTests(unittest.TestCase):
    def test_bilibili_uses_config_data(self):
        from app import bilibili
        self.assertEqual(bilibili.DATA_DIR, config.DATA)

    def test_exe_name_standardized(self):
        self.assertFalse(hasattr(config, 'tool_name'))
        with patch.object(os, 'name', 'nt'):
            self.assertEqual(config.exe_name('ffmpeg'), 'ffmpeg.exe')
        with patch.object(os, 'name', 'posix'):
            self.assertEqual(config.exe_name('ffmpeg'), 'ffmpeg')

    def test_hotkey_parse_mac(self):
        self.assertIsNotNone(hotkey.parse_mac('Ctrl+Alt+D'))
        self.assertIsNotNone(hotkey.parse_mac('Cmd+Shift+F1'))
        self.assertIsNone(hotkey.parse_mac('Shift+D'))
        self.assertIsNotNone(hotkey.parse('Ctrl+Alt+D'))

    def test_macos_fonts(self):
        if sys.platform == 'darwin':
            self.assertEqual(theme.DEFAULT_SANS, 'PingFang SC')
            self.assertEqual(danmaku.DEFAULT_FONT, 'PingFang SC')
        else:
            self.assertEqual(theme.DEFAULT_SANS, 'Microsoft YaHei UI')
            self.assertEqual(danmaku.DEFAULT_FONT, 'Microsoft YaHei')

    def test_darwin_deno_asset_and_windows_unaffected(self):
        with patch.object(runtime_update.sys, 'platform', 'darwin'), \
                patch.object(runtime_update.platform, 'machine', return_value='arm64'):
            self.assertTrue(runtime_update.supported())
            self.assertEqual(runtime_update._asset_name(), 'deno-aarch64-apple-darwin.zip')
        with patch.object(runtime_update.sys, 'platform', 'win32'), \
                patch.object(runtime_update.os, 'name', 'nt'), \
                patch.object(runtime_update.platform, 'machine', return_value='AMD64'):
            self.assertTrue(runtime_update.supported())
            self.assertEqual(runtime_update._asset_name(), 'deno-x86_64-pc-windows-msvc.zip')

    def test_darwin_deno_install_executable(self):
        with tempfile.TemporaryDirectory() as d:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, 'w') as z:
                z.writestr('deno', b'fixture')
            data = buf.getvalue()
            class Resp(io.BytesIO):
                headers = {'Content-Length': str(len(data))}
            class Opener:
                def open(self, *_a, **_kw): return Resp(data)
            with patch.object(runtime_update.sys, 'platform', 'darwin'), \
                 patch.object(runtime_update.os, 'name', 'posix'), \
                 patch.object(runtime_update, 'RUNTIME_DIR', d), \
                 patch.object(runtime_update, 'DENO', os.path.join(d, 'deno')), \
                 patch.object(runtime_update, 'META', os.path.join(d, 'runtime.json')), \
                 patch.object(runtime_update, 'latest', return_value=('fake', 'https://example.org/fake',
                                                                      hashlib.sha256(data).hexdigest(), len(data))), \
                 patch.object(runtime_update, '_opener', return_value=Opener()):
                self.assertEqual(runtime_update.install(), 'fake')
                self.assertTrue(os.access(runtime_update.DENO, os.X_OK))
                self.assertEqual(os.stat(runtime_update.DENO).st_mode & 0o777, 0o755)
                self.assertEqual(runtime_update.deno_path(), runtime_update.DENO)


class SecureStoreTests(unittest.TestCase):
    def test_keychain_chunk_roundtrip(self):
        store = {}
        def add(acc, val):
            if acc in store:
                raise AssertionError(f'unexpected -U style overwrite for {acc}')
            store[acc] = val
        def get(acc):
            return store.get(acc)
        def delete(acc):
            store.pop(acc, None)
        with patch.object(keychain_mac, '_add', side_effect=add), \
                patch.object(keychain_mac, '_get', side_effect=get), \
                patch.object(keychain_mac, '_delete', side_effect=delete):
            payload = b'secret-' * 10000       # > 30KB base64 分块
            ident = '/tmp/example/cookies.bin'
            blob = keychain_mac.protect(payload, ident)
            self.assertTrue(blob.startswith(b'VDSK'))
            self.assertGreater(len(blob), 4)
            self.assertNotIn(b'secret', blob)
            self.assertEqual(keychain_mac.unprotect(blob, ident), payload)
            blob2 = keychain_mac.protect(b'new-data', ident)
            self.assertNotEqual(blob, blob2)
            self.assertEqual(keychain_mac.unprotect(blob2, ident), b'new-data')
            keychain_mac.forget(blob)
            with self.assertRaises(OSError):
                keychain_mac.unprotect(blob, ident)

    def test_no_unencrypted_account_storage(self):
        with patch.object(secure_store.sys, 'platform', 'darwin'), \
                patch.object(secure_store, '_backend', None), \
                patch.object(secure_store.os, 'name', 'posix'):
            self.assertFalse(secure_store.available())
            with self.assertRaises(OSError):
                secure_store.protect(b'test-token')
            with self.assertRaises(OSError):
                secure_store.unprotect(secure_store.MAGIC_PLAIN + b'test-token')

    def test_backend_1arg_and_2arg_compat(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'fixture.bin')
            with patch.object(secure_store, '_backend', (bytes, bytes)):
                secure_store.write(path, b'hello')
                self.assertEqual(secure_store.read(path), b'hello')
            with patch.object(secure_store, '_backend',
                              (lambda data, ident='': data[::-1], lambda data, ident='': data[::-1])):
                secure_store.write(path, b'world')
                self.assertEqual(secure_store.read(path), b'world')
            secure_store.set_backend(lambda b: b[::-1], lambda b: b[::-1])
            try:
                secure_store.write(path, b'again')
                self.assertEqual(secure_store.read(path), b'again')
            finally:
                secure_store.set_backend(None, None)

    def test_cookies_require_encrypted_backend_on_darwin(self):
        from app.core import cookies as core_cookies
        with patch.object(core_cookies.sys, 'platform', 'darwin'), \
                patch.object(secure_store, '_backend', None), \
                patch.object(secure_store.os, 'name', 'posix'):
            self.assertEqual(core_cookies.folder_cookies(), [])
        with patch.object(core_cookies.sys, 'platform', 'darwin'), \
                patch.object(secure_store, '_backend', (bytes, bytes)), \
                patch.object(core_cookies.bilibili, 'load_cookies', return_value=['ok']), \
                patch.object(core_cookies, '_encrypt_plain_cookies'), \
                patch.object(core_cookies, 'cookie_file_names', return_value=[]):
            self.assertEqual(core_cookies.folder_cookies(), ['ok'])


class ProcessAndPanTests(unittest.TestCase):
    def test_single_instance_flock_and_activation(self):
        with tempfile.TemporaryDirectory() as d, patch.object(config, 'DATA', d):
            a = single_instance.SingleInstance()
            b = single_instance.SingleInstance()
            try:
                self.assertTrue(a.primary)
                self.assertFalse(b.primary)
                deadline = time.monotonic() + 2
                seen = False
                while time.monotonic() < deadline:
                    if a.activation_requested():
                        seen = True
                        break
                    time.sleep(0.05)
                self.assertTrue(seen)
            finally:
                a.close()
                b.close()

    def test_pan_env_key_persists(self):
        with tempfile.TemporaryDirectory() as d, patch.object(pan, 'DATA_DIR', d), \
                patch.object(secure_store, 'available', return_value=True), \
                patch.object(secure_store, 'read', side_effect=lambda p: open(p, 'rb').read() if os.path.exists(p) else None), \
                patch.object(secure_store, 'write', side_effect=lambda p, b: (os.makedirs(os.path.dirname(p), exist_ok=True), open(p, 'wb').write(b))):
            env1 = pan._darwin_pan_env()
            self.assertEqual(len(env1['PAN_ENGINE_KEY']), 64)
            env2 = pan._darwin_pan_env()
            self.assertEqual(env1, env2)

    def test_macos_browser_installed(self):
        with tempfile.TemporaryDirectory() as d:
            app_dir = os.path.join(d, 'Google Chrome.app', 'Contents', 'MacOS')
            os.makedirs(app_dir)
            exe = os.path.join(app_dir, 'Google Chrome')
            with open(exe, 'w') as f:
                f.write('#!/bin/sh\n')
            os.chmod(exe, 0o755)
            with patch.object(browser.os.path, 'expanduser',
                              side_effect=lambda p: d if p.startswith('~/') else os.path.expanduser(p)):
                names = [n for n, _ in browser._installed_mac()]
                self.assertIn('Chrome', names)

    def test_macos_page_process_uses_posix_pipe_and_mock_keychain(self):
        """macOS 上的无头网页组件用 POSIX fd 3/4 的 --remote-debugging-pipe，并隔离真实钥匙串。"""
        from link_agent import page_process

        with tempfile.TemporaryDirectory() as d:
            app_dir = os.path.join(d, 'Google Chrome.app', 'Contents', 'MacOS')
            os.makedirs(app_dir)
            exe = os.path.join(app_dir, 'Google Chrome')
            with open(exe, 'w') as f:
                f.write('#!/bin/sh\n')
            os.chmod(exe, 0o755)
            real_expand = os.path.expanduser
            with patch.object(page_process, 'sys') as fake_sys, \
                    patch.object(page_process.os.path, 'expanduser',
                                 side_effect=lambda p: d if p.startswith('~/') else real_expand(p)), \
                    patch.object(page_process.os, 'access', return_value=True), \
                    patch('link_agent.page_process.Path.is_file', autospec=True,
                          side_effect=lambda self: str(self) == exe or self.is_dir()):
                fake_sys.platform = 'darwin'
                self.assertEqual(str(page_process.installed()), exe)

        # launch() 的 POSIX 分支只应传标准 --remote-debugging-pipe 和模拟钥匙串；不能把
        # Windows 的 --remote-debugging-io-pipes 参数带到 macOS。
        captured = {}

        class DummyProc:
            pass

        def fake_popen(cmd, **kwargs):
            captured['cmd'] = cmd
            captured['kwargs'] = kwargs
            return DummyProc()

        with tempfile.TemporaryDirectory() as d, \
                patch.object(page_process, 'sys') as fake_sys, \
                patch.object(page_process.os, 'name', 'posix'), \
                patch.object(page_process.subprocess, 'Popen', side_effect=fake_popen), \
                patch.object(page_process.os, 'close'):
            fake_sys.platform = 'darwin'
            page_process.launch('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', d, ['--x'])
        cmd = captured['cmd']
        self.assertIn('--remote-debugging-pipe', cmd)
        self.assertIn('--use-mock-keychain', cmd)
        self.assertFalse(any('--remote-debugging-io-pipes' in arg for arg in cmd))
        pass_fds = captured['kwargs']['pass_fds']
        self.assertEqual(len(pass_fds), 2)
        self.assertTrue(all(isinstance(fd, int) for fd in pass_fds))


class RequirementsAndGuiTests(unittest.TestCase):
    def test_requirements_match_upstream_pins(self):
        import re
        root = pathlib.Path(__file__).resolve().parent.parent
        def parse(path):
            out = {}
            for line in (root / path).read_text(encoding='utf-8').splitlines():
                line = line.split('#', 1)[0].strip()
                if not line:
                    continue
                m = re.match(r'^([A-Za-z0-9_.\-]+(?:\[[^\]]+\])?)==([^\s]+)$', line)
                if m:
                    out[m.group(1)] = m.group(2)
            return out
        up = parse('requirements.txt')
        mac = parse('requirements-macos.txt')
        for pkg, ver in mac.items():
            self.assertEqual(up.get(pkg), ver, f'version mismatch for {pkg}')

    def test_full_gui_starts_offscreen(self):
        import importlib.util
        if importlib.util.find_spec('PySide6') is None:
            self.skipTest('PySide6 not installed')
        with tempfile.TemporaryDirectory() as d:
            env = dict(os.environ, QT_QPA_PLATFORM='offscreen', VD_DATA_DIR=d, APPDATA=d)
            code = r'''
import sys
from app import gui
gui.MainWindow._check_bili = lambda self: None
gui.MainWindow._restore_tasks = lambda self: None
gui.MainWindow._resume_retry = lambda self: None
gui.MainWindow._secure_cookies = lambda self: None
app = gui.setup_app(sys.argv[:1])
win = gui.MainWindow()
win.show()
app.processEvents()
assert set(win.pages) >= {'parse', 'tasks', 'history', 'log'}
assert win.menuBar() is not None
assert win.composer is not None
win._really_quit = True
win.close()
app.processEvents()
print('GUI_OFFSCREEN_PASS')
'''
            p = subprocess.run([sys.executable, '-X', 'utf8', '-c', code], env=env,
                               capture_output=True, text=True, timeout=90)
            self.assertEqual(p.returncode, 0, p.stdout[-2000:] + '\n' + p.stderr[-2000:])
            self.assertIn('GUI_OFFSCREEN_PASS', p.stdout)

    def test_app_icon_and_menu(self):
        from app import ui_kit
        with tempfile.TemporaryDirectory() as d:
            icon = pathlib.Path(d) / 'app' / 'icon.icns'
            icon.parent.mkdir()
            icon.write_bytes(b'icns')
            with patch.object(ui_kit, 'ROOT', d), patch.object(ui_kit.sys, '_MEIPASS', d, create=True):
                self.assertEqual(ui_kit.app_icon_path(), str(icon))


if __name__ == '__main__':
    unittest.main()
