"""Reject the Windows interpreter combination known to crash in Qt widgets."""
import sys
from importlib.metadata import PackageNotFoundError, version


def check_runtime():
    if sys.platform != 'win32' or sys.version_info < (3, 12):
        return
    try:
        qt_version = version('PyQt6')
    except PackageNotFoundError:
        from PyQt6.QtCore import PYQT_VERSION_STR
        qt_version = PYQT_VERSION_STR
    if tuple(int(part) for part in qt_version.split('.')[:2]) <= (6, 5):
        raise SystemExit('当前 Python 与 PyQt6 6.5 不兼容，已在创建界面前停止。'
                         '请使用项目的 Windows x64 Python 3.11 环境运行或打包。')
