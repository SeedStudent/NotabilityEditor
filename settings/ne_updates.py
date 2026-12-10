"""Parallel GitHub/Gitee release checks and shared update UI."""
from PyQt6 import sip
import os
import sys
import json
from PyQt6.QtCore import QObject, QTimer, QUrl, Qt, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest, QSslSocket
from PyQt6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QPlainTextEdit
from dataclasses import replace

from core.ne_updates import (API_URL, FEED_URL, RELEASES_URL, GITEE_API_URL, GITEE_RELEASES_URL, PAGE_SIZE, MAX_PAGES,
    MAX_RESPONSE_BYTES, NO_RELEASE_NOTES, release_page, release_feed, has_next_page, official_release_url)
from core.ne_version import version_key
from platform_integration.ne_install import VERSION
from ui.ne_ui import add_dialog_header


def select_native_tls():
    # Avoid enumerating/loading unrelated OpenSSL backends on either platform.
    if os.name == 'nt':
        QSslSocket.setActiveBackend('schannel')
    elif sys.platform == 'darwin':
        QSslSocket.setActiveBackend('securetransport')


class _RepositoryChecker(QObject):
    progress = pyqtSignal(str)
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)
    REQUEST_TIMEOUT_MS = 8000
    TOTAL_TIMEOUT_MS = 25000
    RETRY_DELAYS_MS = (500, 1000, 2000)

    def __init__(self, parent=None, provider='github'):
        super().__init__(parent)
        self.provider = provider
        # Select Windows TLS directly. Enumerating all backends first also
        # loads OpenSSL, which can bind to incompatible DLLs on a host PATH.
        # Schannel uses Windows certificates without third-party OpenSSL DLLs.
        select_native_tls()
        self.manager = QNetworkAccessManager(self)
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(lambda: self._failure('连接超时，请检查网络。'))
        self.retry_timer = QTimer(self)
        self.retry_timer.setSingleShot(True)
        self.retry_timer.timeout.connect(self._begin_attempt)
        self.deadline = QTimer(self)
        self.deadline.setSingleShot(True)
        self.deadline.timeout.connect(lambda: self._finish_failure('检查超时，请检查网络或系统代理后重试。'))
        self.reply = None
        self.running = False
        self.attempt = 0
        self.page = 1
        self.releases = []
        self.buffer = bytearray()
        self.source = 'api'

    def start(self):
        if self.running:
            return
        self.running = True
        self.attempt = 0
        self.source = 'api'
        self.deadline.start(self.TOTAL_TIMEOUT_MS)
        self._begin_attempt()

    def cancel(self):
        self.running = False
        self.deadline.stop()
        self.retry_timer.stop()
        self._dispose_reply()

    def _dispose_reply(self):
        self.timeout.stop()
        reply, self.reply = self.reply, None
        if reply is not None:
            # Clear identity before abort, which can emit finished synchronously.
            reply.abort()
            reply.deleteLater()

    def _begin_attempt(self):
        if not self.running:
            return
        self.attempt += 1
        self.page = 1
        self.releases = []
        self.progress.emit('正在检查更新…' if self.attempt == 1
                           else f'正在重试（{self.attempt - 1}/3）…')
        self._request_page()

    def _request_page(self):
        if not self.running:
            return
        if self.provider == 'gitee':
            url = f'{GITEE_API_URL}?per_page={PAGE_SIZE}&page={self.page}'
            accept = b'application/json'
        elif self.source == 'api':
            url = f'{API_URL}?per_page={PAGE_SIZE}&page={self.page}'
            accept = b'application/vnd.github+json'
        else:
            url = FEED_URL if self.page == 1 else f'{FEED_URL}?page={self.page}'
            accept = b'application/atom+xml'
        request = QNetworkRequest(QUrl(url))
        request.setRawHeader(b'Accept', accept)
        request.setRawHeader(b'Cache-Control', b'no-cache')
        request.setRawHeader(b'User-Agent', ('NotabilityEditor/' + VERSION).encode('ascii'))
        if self.provider == 'github':
            request.setRawHeader(b'X-GitHub-Api-Version', b'2022-11-28')
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.SameOriginRedirectPolicy)
        request.setAttribute(QNetworkRequest.Attribute.CacheLoadControlAttribute,
                             QNetworkRequest.CacheLoadControl.AlwaysNetwork)
        request.setAttribute(QNetworkRequest.Attribute.Http2AllowedAttribute, False)
        self.buffer = bytearray()
        reply = self.reply = self.manager.get(request)
        reply.setReadBufferSize(MAX_RESPONSE_BYTES + 1)
        reply.readyRead.connect(lambda: self._read(reply))
        reply.finished.connect(lambda: self._finished(reply))
        self.timeout.start(self.REQUEST_TIMEOUT_MS)

    def _read(self, reply):
        if reply is not self.reply:
            return
        self.buffer.extend(bytes(reply.readAll()))
        if len(self.buffer) > MAX_RESPONSE_BYTES:
            self._failure('发布信息过大，无法读取。')

    def _finished(self, reply):
        if reply is not self.reply or not self.running:
            return
        self._read(reply)
        if reply is not self.reply:
            return
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        link = bytes(reply.rawHeader(b'Link')).decode('ascii', errors='ignore')
        if status == 403 or status == 429:
            reason = ('Gitee' if self.provider == 'gitee' else 'GitHub') + ' 暂时限制访问，请稍后重试。'
        elif status == 404:
            reason = '未找到项目的发布列表。'
        elif reply.error() == QNetworkReply.NetworkError.SslHandshakeFailedError:
            reason = '安全连接失败，请检查系统时间及证书设置。'
        elif reply.error() in (QNetworkReply.NetworkError.ProxyConnectionRefusedError,
                               QNetworkReply.NetworkError.ProxyNotFoundError,
                               QNetworkReply.NetworkError.ProxyTimeoutError,
                               QNetworkReply.NetworkError.ProxyAuthenticationRequiredError):
            reason = '系统代理连接失败，请检查代理设置。'
        elif status != 200 or reply.error() != QNetworkReply.NetworkError.NoError:
            reason = f'发布服务返回 HTTP {status}，请稍后重试。' if status else '无法连接发布服务，请检查网络或系统代理。'
        else:
            reason = ''
        if reason:
            self._failure(reason)
            return
        data = bytes(self.buffer)
        self._dispose_reply()
        try:
            if self.source == 'api':
                self.releases.extend(release_page(data, self.provider))
                # Gitee may omit Link headers. A full page requires checking
                # the following page, including when some tags are unrelated.
                more = has_next_page(link) or (self.provider == 'gitee' and len(json.loads(data)) == PAGE_SIZE)
                next_page = self.page + 1 if more else None
            else:
                releases, next_page = release_feed(data)
                self.releases.extend(releases)
        except (ValueError, UnicodeError, RecursionError):
            self._failure('发布接口返回了无效数据。')
            return
        if next_page is not None:
            if self.page >= MAX_PAGES or next_page != self.page + 1:
                self._failure('发布列表过长，未能完成检查。')
                return
            self.page = next_page
            self._request_page()
            return
        if not self.releases:
            self._failure('项目尚未发布可识别的版本。')
            return
        latest = max(self.releases, key=lambda item: item.key)
        if self.source == 'feed':
            # A valid recent feed is a successful fetch, even for internal builds
            # newer than its entries. Retain its coverage marker in metadata.
            latest = replace(latest, complete=False)
        self.running = False
        self.deadline.stop()
        self.retry_timer.stop()
        self.succeeded.emit(latest)

    def _failure(self, reason):
        if not self.running:
            return
        self._dispose_reply()
        if self.provider == 'github' and self.source == 'api':
            # The public Releases feed remains usable when the REST API is
            # rate limited. Switch once; retries never hammer that failed API.
            self.source = 'feed'
            self.page = 1
            self.releases = []
            self._request_page()
            return
        if self.attempt <= len(self.RETRY_DELAYS_MS):
            self.progress.emit(f'检查未成功，准备重试（{self.attempt}/3）…')
            if self.running:
                self.retry_timer.start(self.RETRY_DELAYS_MS[self.attempt - 1])
        else:
            self._finish_failure(reason)

    def _finish_failure(self, reason):
        if not self.running:
            return
        self.running = False
        self.retry_timer.stop()
        self.deadline.stop()
        self._dispose_reply()
        self.failed.emit(reason)


class ReleaseChecker(QObject):
    """Check both repositories independently and select the highest version."""
    progress = pyqtSignal(str)
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)
    REQUEST_TIMEOUT_MS = 8000
    TOTAL_TIMEOUT_MS = 25000
    RETRY_DELAYS_MS = (500, 1000, 2000)

    def __init__(self, parent=None):
        super().__init__(parent)
        select_native_tls()
        self.running = False
        self.generation = 0
        self.checkers = {}
        self.results = {}
        self.errors = {}
        self.source = ''
        self.deadline = QTimer(self)
        self.deadline.setSingleShot(True)
        self.deadline.timeout.connect(self._complete)

    def start(self):
        if self.running:
            return
        for checker in self.checkers.values():
            checker.cancel()
            checker.deleteLater()
        self.checkers = {}
        self.results = {}
        self.errors = {}
        self.source = ''
        self.running = True
        self.generation += 1
        generation = self.generation
        self.deadline.start(self.TOTAL_TIMEOUT_MS)
        self.progress.emit('正在检查更新…')
        if not self.running:
            return
        for provider in ('gitee', 'github'):
            checker = _RepositoryChecker(self, provider)
            checker.REQUEST_TIMEOUT_MS = self.REQUEST_TIMEOUT_MS
            checker.TOTAL_TIMEOUT_MS = self.TOTAL_TIMEOUT_MS
            checker.RETRY_DELAYS_MS = self.RETRY_DELAYS_MS
            checker.succeeded.connect(lambda release, p=provider, g=generation: self._received(p, g, release, None))
            checker.failed.connect(lambda reason, p=provider, g=generation: self._received(p, g, None, reason))
            self.checkers[provider] = checker
        for checker in self.checkers.values():
            if self.running:
                checker.start()

    def _received(self, provider, generation, release, reason):
        if (not self.running or generation != self.generation
                or provider in self.results or provider in self.errors):
            return
        if release is not None:
            self.results[provider] = release
        else:
            self.errors[provider] = reason
        if len(self.results) + len(self.errors) == 2:
            self._complete()

    def _complete(self):
        if not self.running:
            return
        self.running = False
        self.deadline.stop()
        for provider, checker in self.checkers.items():
            checker.cancel()
            if provider not in self.results and provider not in self.errors:
                self.errors[provider] = '检查超时，请稍后重试。'
        if self.results:
            # Prefer the domestic download page only when version keys tie.
            latest = max(self.results.values(), key=lambda release: (release.key, release.source == 'gitee'))
            # A mirror may publish the same tag without copying its release body.
            if latest.notes == NO_RELEASE_NOTES:
                donor = next((r for r in self.results.values()
                              if r.key == latest.key and r.notes != NO_RELEASE_NOTES), None)
                if donor is not None:
                    latest = replace(latest, notes=donor.notes, notes_format=donor.notes_format,
                                     title=latest.title or donor.title,
                                     published_at=latest.published_at or donor.published_at)
            self.source = latest.source
            latest = replace(latest, checked_sources=tuple(sorted(self.results)),
                             unavailable_sources=tuple(sorted(self.errors)),
                             complete=latest.complete and not self.errors)
            self.succeeded.emit(latest)
        else:
            self.failed.emit('\n'.join(('Gitee' if p == 'gitee' else 'GitHub') + '：' + reason
                                       for p, reason in self.errors.items()))

    def cancel(self):
        self.running = False
        self.deadline.stop()
        for checker in self.checkers.values():
            checker.cancel()


class ReleasePagesDialog(QDialog):
    def __init__(self, owner=None):
        super().__init__(owner)
        self.setObjectName('settingsDialog')
        self.setWindowTitle('前往发布页')
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 24, 26, 22)
        layout.setSpacing(14)
        add_dialog_header(layout, '选择发布页', '点击下方链接，在浏览器中打开对应发布页。')
        for name, url in (('GitHub', RELEASES_URL), ('Gitee', GITEE_RELEASES_URL)):
            label = QLabel(f'{name}：<br><a href="{url}">{url}</a>')
            label.setTextFormat(Qt.TextFormat.RichText)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
            label.setWordWrap(True)
            label.linkActivated.connect(self.open_url)
            layout.addWidget(label)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.hide()
        layout.addWidget(self.message)
        close_button = QPushButton('关闭')
        close_button.clicked.connect(self.reject)
        layout.addWidget(close_button, alignment=Qt.AlignmentFlag.AlignRight)

    def open_url(self, url):
        if url not in (RELEASES_URL, GITEE_RELEASES_URL):
            return
        if not QDesktopServices.openUrl(QUrl(url)):
            self.message.setText('无法打开浏览器，请复制上方链接手动打开。')
            self.message.show()
        else:
            self.message.clear()
            self.message.hide()


class UpdateDialog(QDialog):
    def __init__(self, owner=None):
        super().__init__(owner)
        self.setObjectName('settingsDialog')
        self.setWindowTitle('检查更新')
        self.resize(460, 210)
        self.setMinimumWidth(420)
        self.release_url = GITEE_RELEASES_URL
        self.pages_dialog = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 24, 26, 22)
        layout.setSpacing(14)
        add_dialog_header(layout, '检查更新', f'当前版本：{VERSION}')
        self.status = QLabel('正在检查更新…')
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.setObjectName('dialogTitle')
        layout.addWidget(self.status)
        self.detail = QLabel()
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setWordWrap(True)
        self.detail.hide()
        layout.addWidget(self.detail)
        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        self.notes.setMaximumHeight(180)
        self.notes.hide()
        layout.addWidget(self.notes)
        layout.addStretch()
        row = QHBoxLayout()
        self.retry = QPushButton('重新检查')
        self.retry.clicked.connect(self.check)
        self.visit = QPushButton('前往发布页')
        self.visit.clicked.connect(self.open_release)
        self.close_button = QPushButton('关闭')
        self.close_button.clicked.connect(self.reject)
        row.addWidget(self.retry)
        row.addStretch()
        row.addWidget(self.visit)
        row.addWidget(self.close_button)
        layout.addLayout(row)
        self.checker = ReleaseChecker(self)
        self.checker.progress.connect(self.status.setText)
        self.checker.succeeded.connect(self._success)
        self.checker.failed.connect(self._error)

    def check(self):
        if self.checker.running:
            return
        self.retry.setEnabled(False)
        self.release_url = GITEE_RELEASES_URL
        self.status.setToolTip('')
        self.detail.clear()
        self.detail.hide()
        self.notes.clear()
        self.notes.hide()
        self.checker.start()

    def _success(self, release):
        self.retry.setEnabled(True)
        self.status.setToolTip('')
        current = version_key(VERSION)
        if release.key > current:
            self.status.setText('发现新版本：' + release.version)
            self.release_url = release.url if official_release_url(release.url) else RELEASES_URL
            self.detail.setText('更新说明：')
            self.detail.show()
            self.notes.setPlainText(release.notes)
            self.notes.show()
        else:
            if release.unavailable_sources:
                self.status.setText('未发现新版本')
                self.detail.setText('部分检查暂未完成，可稍后重试。')
                self.detail.show()
            else:
                self.status.setText('当前已是最新版本')
                self.detail.clear()
                self.detail.hide()
            self.release_url = release.url if official_release_url(release.url) else GITEE_RELEASES_URL
            self.notes.clear()
            self.notes.hide()

    def _error(self, reason):
        self.retry.setEnabled(True)
        self.status.setText('获取失败')
        self.status.setToolTip('')
        self.detail.setText('无法检查更新，请检查网络后重试。')
        self.detail.show()
        self.notes.hide()

    def open_release(self):
        if self.pages_dialog is not None:
            self.pages_dialog.raise_()
            self.pages_dialog.activateWindow()
            return
        dialog = self.pages_dialog = ReleasePagesDialog(self)
        def closed(_result):
            self.pages_dialog = None
            dialog.deleteLater()
        dialog.finished.connect(closed)
        dialog.open()

    def done(self, result):
        if self.pages_dialog is not None:
            self.pages_dialog.reject()
        self.checker.cancel()
        super().done(result)

    def closeEvent(self, event):
        self.checker.cancel()
        super().closeEvent(event)


def _update_dialog(owner):
    dialog = getattr(owner, '_update_check_dialog', None)
    if dialog is not None and not sip.isdeleted(dialog):
        dialog.raise_()
        dialog.activateWindow()
        return dialog
    dialog = UpdateDialog(owner)
    owner._update_check_dialog = dialog
    def closed(_result):
        owner._update_check_dialog = None
        dialog.deleteLater()
    dialog.finished.connect(closed)
    return dialog


def show_update_check(owner):
    notification = getattr(owner, '_update_notification_dialog', None)
    if notification is not None and not sip.isdeleted(notification):
        notification.reject()
    dialog = _update_dialog(owner)
    dialog.show()
    dialog.check()
    return dialog


def show_update_available(owner, release):
    if release.key <= version_key(VERSION):
        return None
    # An open manual check already presents update results. Avoid a second
    # dialog or replacing its in-flight request with the background result.
    existing = getattr(owner, '_update_check_dialog', None)
    if existing is not None and not sip.isdeleted(existing):
        return existing
    from settings.ne_update_notification import show_release_notification
    return show_release_notification(owner, release)
