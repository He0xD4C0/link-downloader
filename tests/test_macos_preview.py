"""Offline regression tests for the preview. No third-party sites or account data."""
import hashlib
import http.server
import io
import os
import pathlib
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile

from app import config, core, runtime_update, secure_store
from macos import direct


class Handler(http.server.BaseHTTPRequestHandler):
    data = b'owned fixture\n' * 50000

    def do_GET(self):
        if self.path == '/redirect':
            self.send_response(302)
            self.send_header('Location', '/file')
            self.end_headers()
            return
        self.send_response(200)
        self.send_header('Content-Length', str(len(self.data) + (100 if self.path == '/short' else 0)))
        self.end_headers()
        try:
            self.wfile.write(self.data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, *args):
        pass


class DirectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f'http://127.0.0.1:{cls.server.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dest = pathlib.Path(self.tmp.name) / 'test.zip'

    def test_download_and_progress(self):
        calls = []
        direct.download(self.url + '/file', self.dest, lambda *args: calls.append(args))
        self.assertEqual(self.dest.read_bytes(), Handler.data)
        self.assertEqual(calls[-1], (len(Handler.data), len(Handler.data)))
        self.assertEqual(list(self.dest.parent.iterdir()), [self.dest])

    def test_redirect(self):
        direct.download(self.url + '/redirect', self.dest)
        self.assertEqual(self.dest.read_bytes(), Handler.data)

    def test_no_overwrite(self):
        self.dest.write_bytes(b'old')
        with self.assertRaises(FileExistsError):
            direct.download(self.url + '/file', self.dest)
        self.assertEqual(self.dest.read_bytes(), b'old')

    def test_racing_destination(self):
        def progress(*_):
            if not self.dest.exists():
                self.dest.write_bytes(b'other process')
        with self.assertRaises(FileExistsError):
            direct.download(self.url + '/file', self.dest, progress)
        self.assertEqual(self.dest.read_bytes(), b'other process')
        self.assertEqual(list(self.dest.parent.iterdir()), [self.dest])

    def test_cancel_cleans_own_temp(self):
        stop = threading.Event()
        with self.assertRaises(direct.Cancelled):
            direct.download(self.url + '/file', self.dest, lambda *_: stop.set(), stop.is_set)
        self.assertEqual(list(self.dest.parent.iterdir()), [])

    def test_truncated_response(self):
        with self.assertRaises(Exception):
            direct.download(self.url + '/short', self.dest)
        self.assertEqual(list(self.dest.parent.iterdir()), [])

    def test_invalid_schemes_credentials(self):
        for url in ('file:///tmp/file', 'ftp://example.org/foo', 'https://user:pass@example.org/x'):
            with self.assertRaises(ValueError):
                direct.validate_url(url)

    def test_suggested_name(self):
        self.assertEqual(direct.suggested_name('https://example.org/path/a%2Fb.zip'), 'a_b.zip')


class PlatformTests(unittest.TestCase):
    def test_core_import_and_extract(self):
        self.assertEqual(core.extract_urls('文件 https://example.org/test.zip'), ['https://example.org/test.zip'])

    def test_darwin_private_data(self):
        with patch.object(config.sys, 'platform', 'darwin'):
            self.assertTrue(config.data_root().endswith('/Library/Application Support/LinkDownloader Mac/Data'))

    def test_darwin_ffmpeg(self):
        with tempfile.TemporaryDirectory() as d:
            folder = pathlib.Path(d) / 'ffmpeg'
            folder.mkdir()
            for name in ('ffmpeg', 'ffprobe'):
                f = folder / name
                f.write_text('#!/bin/sh\n')
                f.chmod(0o700)
            with patch.object(config.sys, 'platform', 'darwin'), patch.object(config, 'ROOT', d):
                self.assertEqual(config.ffmpeg_dir(), str(folder))

    def test_darwin_deno_asset(self):
        with patch.object(runtime_update.sys, 'platform', 'darwin'), patch.object(runtime_update.platform, 'machine', return_value='arm64'):
            self.assertTrue(runtime_update.supported())
            self.assertEqual(runtime_update._asset_name(), 'deno-aarch64-apple-darwin.zip')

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
                 patch.object(runtime_update, 'RUNTIME_DIR', d), \
                 patch.object(runtime_update, 'DENO', os.path.join(d, 'deno')), \
                 patch.object(runtime_update, 'META', os.path.join(d, 'runtime.json')), \
                 patch.object(runtime_update, 'latest', return_value=('fake','https://example.org/fake',hashlib.sha256(data).hexdigest(),len(data))), \
                 patch.object(runtime_update, '_opener', return_value=Opener()):
                self.assertEqual(runtime_update.install(), 'fake')
                self.assertTrue(os.access(runtime_update.DENO, os.X_OK))
                self.assertEqual(runtime_update.deno_path(), runtime_update.DENO)

    def test_no_unencrypted_account_storage(self):
        with patch.object(secure_store.sys, 'platform', 'darwin'):
            with self.assertRaises(OSError):
                secure_store.protect(b'test-token')
            with self.assertRaises(OSError):
                secure_store.unprotect(secure_store.MAGIC_PLAIN + b'test-token')


if __name__ == '__main__':
    unittest.main()
