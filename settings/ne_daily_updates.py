"""One quiet GitHub/Gitee check on the first launch of each local day."""
import os
from pathlib import Path
import tempfile

from PyQt6 import sip
from PyQt6.QtCore import QObject, QDate, QLockFile, QSettings, QTimer, Qt
from PyQt6.QtWidgets import QApplication

from core.ne_version import version_key
from platform_integration.ne_install import VERSION
from settings.ne_updates import ReleaseChecker, show_update_available
from settings.ne_update_preferences import automatic_enabled, ignored_release

LAST_CHECK_DATE = 'updates/last_automatic_check_date'


def claim_daily_check(settings, *, today=None, lock_path=None):
    """Persist the attempt before networking, also across simultaneous launches."""
    day = (today or QDate.currentDate()).toString(Qt.DateFormat.ISODate)
    if lock_path is None:
        from platform_integration.ne_paths import data_directory
        directory = data_directory()
        directory.mkdir(parents=True, exist_ok=True)
        lock_path = directory / 'daily-update-check.lock'
    lock = QLockFile(str(lock_path))
    if not lock.tryLock(0):
        return False
    try:
        settings.sync()
        if settings.value(LAST_CHECK_DATE, '', type=str) == day:
            return False
        settings.setValue(LAST_CHECK_DATE, day)
        settings.sync()
        return settings.status() == QSettings.Status.NoError
    finally:
        lock.unlock()


class DailyUpdateCheck(QObject):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.checker = None
        self.started = False
        self.stopped = False
        self.release = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.start)
        self.notify_timer = QTimer(self)
        self.notify_timer.setSingleShot(True)
        self.notify_timer.timeout.connect(self.notify)

    def start(self):
        if self.started or self.stopped:
            return
        if not automatic_enabled(self.owner.color_settings):
            return
        self.started = True
        try:
            due = claim_daily_check(self.owner.color_settings)
        except OSError:
            return
        if not due:
            return
        self.checker = ReleaseChecker(self)
        self.checker.succeeded.connect(self.success)
        # Automatic failures remain quiet. Manual checking retains its errors.
        self.checker.start()

    def success(self, release):
        if (self.stopped or not automatic_enabled(self.owner.color_settings)
                or release.key <= version_key(VERSION)
                or ignored_release(self.owner.color_settings, release)):
            return
        self.release = release
        self.notify()

    def notify(self):
        if self.stopped or self.release is None or sip.isdeleted(self.owner):
            return
        if (not automatic_enabled(self.owner.color_settings)
                or ignored_release(self.owner.color_settings, self.release)):
            self.release = None
            return
        # Wait for startup/save dialogs and minimized windows without blocking
        # document loading, painting or editing while the network request runs.
        if (not self.owner.isVisible() or self.owner.isMinimized()
                or QApplication.activeModalWidget() is not None
                or QApplication.mouseButtons() != Qt.MouseButton.NoButton):
            self.notify_timer.start(1000)
            return
        release, self.release = self.release, None
        show_update_available(self.owner, release)

    def cancel(self):
        self.stopped = True
        self.release = None
        self.timer.stop()
        self.notify_timer.stop()
        if self.checker is not None:
            self.checker.cancel()


def schedule_daily_update_check(owner):
    existing = getattr(owner, '_daily_update_check', None)
    if existing is not None and not sip.isdeleted(existing) and not existing.stopped:
        if not existing.started and not existing.timer.isActive():
            existing.timer.start(1500)
        return existing
    if existing is not None and not sip.isdeleted(existing):
        existing.deleteLater()
    checker = owner._daily_update_check = DailyUpdateCheck(owner)
    checker.timer.start(1500)
    return checker
