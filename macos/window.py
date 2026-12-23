"""Distinct native Qt frontend for the first Apple Silicon preview (GPL-3.0)."""
from pathlib import Path
import os
import subprocess
import sys
import threading
import time

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QAction, QKeySequence
from PySide6.QtWidgets import (QApplication, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QMainWindow,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea,
                               QTabWidget, QVBoxLayout, QWidget)
from app import core, config
from app.core.redaction import redact
from macos import direct


def _reveal_path(path, fallback_dir=''):
    """在 Finder 中高亮选中已下载文件；文件不存在或非 macOS 时打开所在目录。"""
    target = str(path or '')
    if sys.platform == 'darwin' and target and os.path.exists(target):
        try:
            subprocess.Popen(['open', '-R', target])
            return
        except OSError:
            pass
    folder = str(Path(target).parent) if target else str(fallback_dir or '')
    if folder:
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))


def button(text, slot):
    b = QPushButton(text)
    b.clicked.connect(slot)
    return b


class Bridge(QObject):
    result = Signal(object)
    parse_error = Signal(str)
    parse_status = Signal(str)
    expanded = Signal(object)
    parse_settled = Signal()
    task = Signal(object)
    direct_progress = Signal(object, object, object)
    direct_done = Signal(object, str, str)


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('LinkDownloader Mac · 2.9.2 / Preview 1')
        self.resize(860, 620)
        self.settings = config.Settings()
        self.settings.cookie_mode = 'none'
        self.settings.embed_cover = False
        self.settings.save_subs = self.settings.save_danmaku = False
        self.settings.burn_danmaku = False
        self.settings.check_core_update = self.settings.auto_core_update = False
        # Keep this anonymous preview session separate; no credential or signed-URL history is persisted.
        self.folder = Path(config.DEFAULT_DOWNLOAD_DIR).with_name('LinkDownloader Mac')
        self.bridge = Bridge(self)
        self.parser = core.Parser(lambda: self.settings, lambda *_: None, workers=2)
        self.manager = core.DownloadManager(lambda: self.settings, self.bridge.task.emit, lambda *_: None)
        self.task_rows = {}
        self.direct_rows = {}
        self._direct_threads = []
        self.pending = 0
        self.closing = False
        self.bridge.result.connect(self.show_result)
        self.bridge.parse_error.connect(self.error)
        self.bridge.parse_status.connect(self.statusBar().showMessage)
        self.bridge.expanded.connect(self.show_collection)
        self.bridge.parse_settled.connect(self.finish_parse)
        self.bridge.task.connect(self.update_task)
        self.bridge.direct_progress.connect(self.direct_progress)
        self.bridge.direct_done.connect(self.direct_done)
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(24, 20, 24, 18)
        header = QLabel('LinkDownloader Mac')
        header.setStyleSheet('font-size: 25px; font-weight: 600;')
        layout.addWidget(header)
        layout.addWidget(QLabel('Apple Silicon 预览版 · 仅下载本人拥有权利或获授权的内容'))
        self.input = QPlainTextEdit()
        self.input.setPlaceholderText('粘贴视频网页地址、B站 BV 号或直接文件链接')
        self.input.setMaximumHeight(96)
        layout.addWidget(self.input)
        actions = QHBoxLayout()
        self.parse_btn = button('解析视频', self.parse)
        actions.addWidget(self.parse_btn)
        self.direct_btn = button('直接下载文件…', self.start_direct)
        actions.addWidget(self.direct_btn)
        actions.addStretch()
        actions.addWidget(button('选择下载目录…', self.choose_folder))
        actions.addWidget(button('打开下载目录', self.open_folder))
        layout.addLayout(actions)
        self.folder_label = QLabel(str(self.folder))
        self.folder_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.folder_label)
        self.tabs = QTabWidget()
        self.result_box = self.tab('解析结果')
        self.task_box = self.tab('下载任务')
        layout.addWidget(self.tabs, 1)
        self.setCentralWidget(root)
        action = QAction('粘贴链接', self)
        action.setShortcut(QKeySequence('Ctrl+Shift+V')) # Qt maps Ctrl to Command on macOS
        action.triggered.connect(lambda: self.input.insertPlainText(QApplication.clipboard().text()))
        self.addAction(action)
        self.statusBar().showMessage('就绪 · 网盘分享、登录、BT 和 Telegram 暂不可用')

    def tab(self, name):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        area = QWidget()
        box = QVBoxLayout(area)
        box.setAlignment(Qt.AlignTop)
        scroll.setWidget(area)
        self.tabs.addTab(scroll, name)
        return box

    def add_card(self, box, title):
        frame = QFrame()
        frame.setFrameShape(QFrame.StyledPanel)
        v = QVBoxLayout(frame)
        label = QLabel(title)
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        v.addWidget(label)
        box.addWidget(frame)
        return v

    def urls(self):
        return core.extract_urls(self.input.toPlainText())

    def error(self, message):
        self.statusBar().showMessage(message)
        self.add_card(self.result_box, message)

    def parse(self):
        urls = self.urls()
        if not urls:
            self.error('请输入 HTTP(S) 视频网页链接或 B站 BV 号。')
            return
        if self.pending:
            return
        self.tabs.setCurrentIndex(0)
        for url in urls[:20]:
            self.submit(url)
        self.parse_btn.setEnabled(not self.pending)
        if self.pending:
            self.statusBar().showMessage(f'解析中：{self.pending} 条链接')

    def submit(self, url):
        try:
            direct.validate_url(url)
        except ValueError as e:
            self.error(str(e))
            return
        self.pending += 1
        # Core may emit multiple results per playlist; track worker completion in finally.
        def work():
            try:
                self.parser._run(url,
                    lambda _u, video: self.bridge.result.emit(video),
                    lambda _u, message, _raw: self.bridge.parse_error.emit(redact(str(message))[:250]),
                    lambda _u, collection: self.bridge.expanded.emit(collection),
                    probe=False,
                    on_status=lambda _u, msg: self.bridge.parse_status.emit(msg),
                    wanted=lambda: not self.closing)
            except Exception as e:
                # No URLs, credentials or raw network errors on screen.
                self.bridge.parse_error.emit('解析失败：' + type(e).__name__ + '（请核对链接及网络）')
            finally:
                self.bridge.parse_settled.emit()
        (self.parser.slow if core.needs_queue(url) else self.parser.pool).submit(work)

    def finish_parse(self):
        self.pending = max(0, self.pending - 1)
        self.parse_btn.setEnabled(not self.pending)
        if not self.pending:
            self.statusBar().showMessage('解析结束')

    def show_collection(self, collection):
        name = str(collection.get('title') or '合集')
        card = self.add_card(self.result_box, name + ' · 预览版请逐条粘贴单个视频链接')
        card.addWidget(QLabel('合集批量选集尚未开放。'))

    def show_result(self, video):
        card = self.add_card(self.result_box, video.title)
        meta = QLabel(str(video.platform))
        meta.setTextFormat(Qt.PlainText)
        card.addWidget(meta)
        combo = QComboBox()
        for option in video.options:
            combo.addItem(option.label, option)
        actions = QHBoxLayout()
        actions.addWidget(combo, 1)
        start = button('下载', lambda: self.start_video(video, combo.currentData()))
        start.setEnabled(bool(video.options) and not video.info.get('has_drm'))
        actions.addWidget(start)
        card.addLayout(actions)

    def choose_folder(self):
        d = QFileDialog.getExistingDirectory(self, '下载目录', str(self.folder.parent))
        if d:
            self.folder = Path(d)
            self.folder_label.setText(d)

    def open_folder(self):
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder)))
        except OSError:
            self.error('无法打开下载目录')

    def start_video(self, video, option):
        if not option or self.closing or video.info.get('has_drm'):
            return
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            self.error('无法创建下载目录')
            return
        if not config.ffmpeg_dir():
            QMessageBox.warning(self, '缺少 FFmpeg', '请安装原生 FFmpeg / FFprobe 后重试。')
            return
        if any(t.video.url == video.url and t.option.selection == option.selection and t.active
               for t in self.manager.tasks):
            self.statusBar().showMessage('此任务已经在下载队列中')
            return
        t = core.DownloadTask(video, option, str(self.folder))
        t.save_subs = t.save_danmaku = False
        self.manager.add(t)
        self.tabs.setCurrentIndex(1)

    def update_task(self, t):
        if t.id not in self.task_rows:
            box = self.add_card(self.task_box, t.video.title + ' · ' + t.option.label)
            bar = QProgressBar()
            label = QLabel()
            label.setTextFormat(Qt.PlainText)
            box.addWidget(bar)
            box.addWidget(label)
            row = QHBoxLayout()
            pause = button('暂停', lambda: self.manager.pause(t))
            resume = button('继续 / 重试', lambda: self.manager.resume(t))
            reveal = button('在 Finder 打开', lambda: _reveal_path(t.filepath, t.out_dir))
            for b in (pause, resume, reveal):
                row.addWidget(b)
            row.addStretch()
            box.addLayout(row)
            self.task_rows[t.id] = bar, label, pause, resume
        bar, label, pause, resume = self.task_rows[t.id]
        bar.setValue(round(100 * max(0, min(1, t.progress))))
        label.setText(core.STATUS_TEXT.get(t.status, t.status) +
                      (f' · {t.speed / 1024**2:.1f} MB/s' if t.speed else '') +
                      (' · 下载失败，请检查链接、授权和网络' if t.status == core.FAILED else ''))
        pause.setEnabled(t.status in (core.RUNNING, core.QUEUED) and not t.live)
        resume.setEnabled(t.status in (core.PAUSED, core.FAILED, core.CANCELED))

    def start_direct(self):
        urls = self.urls()
        if len(urls) != 1:
            self.error('直接下载支持一次一条 HTTP(S) 文件链接。')
            return
        url = urls[0]
        try:
            name = direct.suggested_name(url)
            self.folder.mkdir(parents=True, exist_ok=True)
        except (ValueError, OSError) as e:
            self.error(str(e))
            return
        path, _ = QFileDialog.getSaveFileName(self, '保存文件（不会覆盖已有文件）', str(self.folder / name))
        if not path:
            return
        if os.path.lexists(path):
            self.error('文件已存在，请选择新的名称。')
            return
        token = object()
        stop = threading.Event()
        box = self.add_card(self.task_box, Path(path).name)
        bar, label = QProgressBar(), QLabel('下载中…')
        label.setTextFormat(Qt.PlainText)
        box.addWidget(bar)
        box.addWidget(label)
        cancel = button('取消', stop.set)
        reveal = button('在 Finder 打开', lambda: _reveal_path(path, str(Path(path).parent)))
        reveal.setEnabled(False)
        box.addWidget(cancel)
        box.addWidget(reveal)
        self.direct_rows[token] = (bar, label, stop, cancel, reveal)
        self.tabs.setCurrentIndex(1)
        def work():
            last = 0.0
            def report(done, total):
                nonlocal last
                now = time.monotonic()
                if now - last >= 0.1 or done == total:
                    last = now
                    self.bridge.direct_progress.emit(token, done, total)
            try:
                direct.download(url, path, report, stop.is_set)
            except direct.Cancelled:
                self.bridge.direct_done.emit(token, '', '已取消')
            except FileExistsError:
                self.bridge.direct_done.emit(token, '', '目标文件已存在，未覆盖')
            except ValueError as e:
                self.bridge.direct_done.emit(token, '', '失败：' + str(e))
            except Exception as e:
                self.bridge.direct_done.emit(token, '', '失败：' + type(e).__name__)
            else:
                self.bridge.direct_done.emit(token, path, '已完成')
        thread = threading.Thread(target=work, daemon=True)
        self._direct_threads.append(thread)
        thread.start()

    def direct_progress(self, token, done, total):
        bar, label, *_ = self.direct_rows[token]
        if total:
            bar.setRange(0, 100)
            bar.setValue(min(100, int(done / total * 100)))
        else:
            bar.setRange(0, 0)
        label.setText(f'已下载 {done / 1024**2:.1f} MB')

    def direct_done(self, token, path, status):
        bar, label, stop, cancel, reveal = self.direct_rows[token]
        bar.setRange(0, 100)
        bar.setValue(100 if path else 0)
        label.setText(status)
        cancel.setEnabled(False)
        reveal.setEnabled(bool(path))
        stop.set()

    def closeEvent(self, event):
        active = self.pending or any(t.active for t in self.manager.tasks) or any(
            not row[2].is_set() for row in self.direct_rows.values())
        if active and QMessageBox.question(self, '还有活动任务', '退出会暂停视频任务并取消直链下载。'
            '本预览版不会保存任务列表。确定退出？') != QMessageBox.Yes:
            event.ignore()
            return
        self.closing = True
        self.manager.pause_for_exit()
        deadline = time.monotonic() + 3
        for t in self.manager.tasks:
            if t.active:
                t._settled.wait(max(0, deadline - time.monotonic()))
        self.parser.pool.shutdown(wait=False, cancel_futures=True)
        self.parser.slow.shutdown(wait=False, cancel_futures=True)
        for row in self.direct_rows.values():
            row[2].set()
        for thread in self._direct_threads:
            thread.join(timeout=max(0, deadline - time.monotonic()))
        event.accept()


def run():
    app = QApplication(sys.argv)
    app.setApplicationName('LinkDownloader Mac')
    win = Window()
    win.show()
    return app.exec()
