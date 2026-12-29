"""仅在测试入口显式启用，在本轮的下载进程中制造指定故障。"""
import os
from pathlib import Path


def install(base):
    from link_agent import worker
    worker.AGAIN = 0, 0         # 断了照样接着要，只是不用真等那么久
    marker = base / 'test-fault'

    def current_kind():
        try:
            return marker.read_text('ascii') if marker.is_file() else ''
        except OSError:
            return ''

    def available_space(folder):
        kind = current_kind()
        if kind == 'disk-before':
            return 12
        if kind == 'disk-after' and any(p.stat().st_size for p in folder.glob('part-*.bin')):
            return 12
        return 1024**3
    worker.available_space = available_space

    from app import ffmpeg_runner
    real_run_ffmpeg = ffmpeg_runner.run_ffmpeg

    def abort_render(*args, render_path, **kwargs):
        kind = current_kind()
        if kind not in ('render-crash', 'render-fail'):
            return real_run_ffmpeg(*args, render_path=render_path, **kwargs)
        Path(render_path).write_bytes(b'partial file from the fixture')
        if kind == 'render-crash':
            os._exit(71)
        raise RuntimeError('controlled failure')
    ffmpeg_runner.run_ffmpeg = abort_render

    from link_agent.store import Store
    original = Store.update

    def after_rename(self, job_id, **changes):
        if changes.get('status') == 'completed' and current_kind() == 'published':
            os._exit(72)
        return original(self, job_id, **changes)
    Store.update = after_rename
