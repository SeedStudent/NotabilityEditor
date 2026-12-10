"""A release announcement, separate from the manual update checker."""
from datetime import datetime

from PyQt6 import sip
from PyQt6.QtCore import QSettings, Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from core.ne_updates import RELEASES_URL, official_release_url
from platform_integration.ne_install import VERSION
from settings.ne_update_preferences import IGNORED_VERSION, show_update_preferences
from ui.ne_release_notes import ReleaseNotesView


STYLE = '''
QDialog#releaseNotification {background:#f5f8ff;}
QDialog#releaseNotification QLabel {color:#475569; font-size:13px; background:transparent;}
QDialog#releaseNotification QLabel#releaseBadge {color:#1d4ed8; background:#e2ecff;
    border-radius:10px; padding:5px 12px; font-size:12px; font-weight:600;}
QDialog#releaseNotification QLabel#releaseHeading {color:#0f172a; font-size:27px; font-weight:700;}
QDialog#releaseNotification QLabel#releaseVersion {color:#1d4ed8; font-size:17px; font-weight:600;}
QDialog#releaseNotification QLabel#releaseMeta {color:#64748b; font-size:12px;}
QDialog#releaseNotification QFrame#releaseCard {background:white; border:1px solid #dce5f3; border-radius:12px;}
QDialog#releaseNotification QLabel#releaseCardTitle {color:#0f172a; font-size:15px; font-weight:600;}
QDialog#releaseNotification QTextBrowser {background:white; color:#334155; border:0; font-size:14px; selection-background-color:#c7dcff;}
QDialog#releaseNotification QPushButton {background:white; color:#334155; border:1px solid #cbd5e1;
    border-radius:8px; padding:9px 18px; min-height:20px; font-size:13px;}
QDialog#releaseNotification QPushButton:hover {background:#edf3ff; border-color:#93b4f5;}
QDialog#releaseNotification QPushButton:focus {border:2px solid #2563eb; padding:8px 17px;}
QDialog#releaseNotification QPushButton#releasePrimary {background:#2563eb; color:white; border-color:#2563eb; font-weight:600;}
QDialog#releaseNotification QPushButton#releasePrimary:hover {background:#1d4ed8;}
QDialog#releaseNotification QPushButton#releaseQuiet {background:transparent; color:#64748b; border:0; padding:5px 0; min-width:0;}
QDialog#releaseNotification QPushButton#releaseQuiet:hover {color:#1d4ed8;}
QDialog#releaseNotification QPushButton#releaseQuiet:focus {border:1px solid #2563eb; padding:4px 0;}
QDialog#releaseNotification QLabel#releaseError {color:#b45309;}
'''


def _label(text, name):
    label = QLabel(text)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


class ReleaseNotificationDialog(QDialog):
    def __init__(self, owner, release):
        super().__init__(owner)
        self.release = release
        self.setObjectName('releaseNotification')
        self.setWindowTitle('发现新版本 · NotabilityEditor')
        self.setStyleSheet(STYLE)
        self.resize(740, 650)
        self.setMinimumSize(520, 420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 22)
        layout.setSpacing(12)
        badge = _label('版本更新', 'releaseBadge')
        layout.addWidget(badge, alignment=Qt.AlignmentFlag.AlignLeft)
        self.heading = _label('新版本已就绪', 'releaseHeading')
        layout.addWidget(self.heading)
        self.version_label = _label(release.version, 'releaseVersion')
        layout.addWidget(self.version_label)
        metadata = '当前版本 ' + VERSION
        try:
            published = datetime.fromisoformat(release.published_at.replace('Z', '+00:00'))
            metadata += '  ·  发布于 ' + published.astimezone().strftime('%Y-%m-%d %H:%M')
        except (ValueError, OverflowError, OSError):
            pass  # The API may omit the publication date.
        metadata += '  ·  ' + ('Gitee' if release.source == 'gitee' else 'GitHub')
        self.detail = _label(metadata, 'releaseMeta')
        layout.addWidget(self.detail)
        card = QFrame(self)
        card.setObjectName('releaseCard')
        content = QVBoxLayout(card)
        content.setContentsMargins(18, 16, 18, 12)
        content.setSpacing(10)
        content.addWidget(_label('本次更新', 'releaseCardTitle'))
        self.release_title = _label(release.title or 'NotabilityEditor ' + release.version, 'releaseMeta')
        content.addWidget(self.release_title)
        self.notes = ReleaseNotesView(card)
        self.notes.show_release(release)
        content.addWidget(self.notes, 1)
        layout.addWidget(card, 1)
        self.message = _label('', 'releaseError')
        self.message.hide()
        layout.addWidget(self.message)
        options = QHBoxLayout()
        self.ignore = QPushButton('忽略此版本')
        self.ignore.setObjectName('releaseQuiet')
        self.ignore.clicked.connect(self.ignore_version)
        options.addWidget(self.ignore)
        options.addStretch()
        self.preferences = QPushButton('推送设置')
        self.preferences.setObjectName('releaseQuiet')
        self.preferences.clicked.connect(lambda: show_update_preferences(owner))
        options.addWidget(self.preferences)
        layout.addLayout(options)
        actions = QHBoxLayout()
        hint = _label('打开发布页查看与下载更新', 'releaseMeta')
        actions.addWidget(hint, 1)
        self.close_button = QPushButton('稍后提醒')
        self.close_button.setToolTip('下次每日启动检查时再次提醒')
        self.close_button.clicked.connect(self.reject)
        actions.addWidget(self.close_button)
        self.visit = QPushButton('查看新版本')
        self.visit.setObjectName('releasePrimary')
        self.visit.clicked.connect(self.open_release)
        actions.addWidget(self.visit)
        layout.addLayout(actions)
        for button in (self.ignore, self.preferences, self.close_button, self.visit):
            button.setAutoDefault(False)

    def open_release(self):
        url = self.release.url if official_release_url(self.release.url) else RELEASES_URL
        if not QDesktopServices.openUrl(QUrl(url)):
            self.message.setText('无法打开浏览器，请稍后重试。')
            self.message.show()

    def ignore_version(self):
        settings = self.parent().color_settings
        settings.setValue(IGNORED_VERSION, self.release.version)
        settings.sync()
        if settings.status() != QSettings.Status.NoError:
            self.message.setText('忽略设置未能保存，请检查数据目录权限后重试。')
            self.message.show()
            return
        self.reject()


def show_release_notification(owner, release):
    existing = getattr(owner, '_update_notification_dialog', None)
    if existing is not None and not sip.isdeleted(existing):
        if existing.release.key >= release.key:
            return existing
        existing.reject()
    dialog = ReleaseNotificationDialog(owner, release)
    owner._update_notification_dialog = dialog
    def closed(_result):
        if getattr(owner, '_update_notification_dialog', None) is dialog:
            owner._update_notification_dialog = None
        dialog.deleteLater()
    dialog.finished.connect(closed)
    dialog.show()
    return dialog
