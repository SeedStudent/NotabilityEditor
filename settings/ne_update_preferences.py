"""User controls for release notifications, shared by manual and daily checks."""
from PyQt6 import sip
from PyQt6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QLabel,
                            QPushButton, QVBoxLayout)
from core.ne_version import version_key
from ui.ne_ui import add_dialog_header

AUTOMATIC_ENABLED = 'updates/automatic_notifications'
IGNORED_VERSION = 'updates/ignored_version'


def automatic_enabled(settings):
    return settings.value(AUTOMATIC_ENABLED, True, type=bool)


def ignored_release(settings, release):
    value = settings.value(IGNORED_VERSION, '', type=str)
    try:
        return bool(value) and version_key(value) == release.key
    except ValueError:
        return False


class UpdatePreferencesDialog(QDialog):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.settings = owner.color_settings
        self.setObjectName('settingsDialog')
        self.setWindowTitle('更新与推送')
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 24, 26, 22)
        layout.setSpacing(14)
        add_dialog_header(layout, '更新与推送', '发现新版本时，展示版本信息和完整更新说明。')
        self.automatic = QCheckBox('自动检查并推送新版本')
        self.automatic.setChecked(automatic_enabled(self.settings))
        layout.addWidget(self.automatic)
        description = QLabel('每天首次启动后在后台检查 GitHub 与 Gitee。'
                             '仅有更高版本时提醒；网络失败时保持安静。'
                             '关闭推送后，仍可使用“帮助 → 检查更新”。')
        description.setWordWrap(True)
        layout.addWidget(description)
        self.ignored = self.settings.value(IGNORED_VERSION, '', type=str)
        self.reset_ignored = False
        self.ignored_label = QLabel()
        self.ignored_label.setWordWrap(True)
        layout.addWidget(self.ignored_label)
        self.restore = QPushButton('恢复该版本的推送')
        self.restore.clicked.connect(self.restore_version)
        layout.addWidget(self.restore)
        self.refresh_ignored()
        self.check = QPushButton('立即检查更新…')
        self.check.clicked.connect(self.check_now)
        layout.addWidget(self.check)
        self.message = QLabel()
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText('保存')
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def refresh_ignored(self):
        self.ignored_label.setText('已忽略版本：' + self.ignored if self.ignored else '未忽略任何版本')
        self.restore.setEnabled(bool(self.ignored))

    def restore_version(self):
        self.ignored = ''
        self.reset_ignored = True
        self.refresh_ignored()

    def check_now(self):
        from settings.ne_updates import show_update_check
        show_update_check(self.owner)

    def accept(self):
        self.settings.setValue(AUTOMATIC_ENABLED, self.automatic.isChecked())
        if self.reset_ignored:
            self.settings.remove(IGNORED_VERSION)
        self.settings.sync()
        from PyQt6.QtCore import QSettings
        if self.settings.status() != QSettings.Status.NoError:
            self.message.setText('设置未能保存，请检查数据目录权限后重试。')
            return
        from settings.ne_daily_updates import schedule_daily_update_check
        checker = getattr(self.owner, '_daily_update_check', None)
        if not self.automatic.isChecked():
            if checker is not None and not sip.isdeleted(checker):
                checker.cancel()
        else:
            schedule_daily_update_check(self.owner)
        super().accept()


def show_update_preferences(owner):
    existing = getattr(owner, '_update_preferences_dialog', None)
    if existing is not None and not sip.isdeleted(existing):
        existing.show()
        existing.raise_()
        existing.activateWindow()
        return existing
    dialog = UpdatePreferencesDialog(owner)
    owner._update_preferences_dialog = dialog
    def closed(_result):
        owner._update_preferences_dialog = None
        dialog.deleteLater()
    dialog.finished.connect(closed)
    dialog.show()
    return dialog
