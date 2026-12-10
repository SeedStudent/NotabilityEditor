"""Opt-in Windows profile isolation for independent application validation.

Pass --profile-dir ABSOLUTE_DIRECTORY before opening a note. Without this
option the normal data and settings paths are unchanged.
"""
import os
from pathlib import Path


def configure_profile(arguments):
    if '--profile-dir' not in arguments:
        return None
    index = arguments.index('--profile-dir')
    if os.name != 'nt' or index + 1 >= len(arguments):
        raise SystemExit('--profile-dir requires an absolute Windows directory')
    root = Path(arguments[index + 1])
    if not root.is_absolute():
        raise SystemExit('--profile-dir requires an absolute Windows directory')
    root = root.resolve()
    for variable, name in (('APPDATA', 'roaming'), ('LOCALAPPDATA', 'local')):
        directory = root / name
        directory.mkdir(parents=True, exist_ok=True)
        os.environ[variable] = str(directory)
    # Keep the optional CPU DLL initialization ahead of Qt, as at normal startup.
    from infrastructure import ne_ai_runtime
    from PyQt6 import QtCore
    QSettings = QtCore.QSettings
    settings = root / 'settings'
    settings.mkdir(parents=True, exist_ok=True)
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    for scope in (QSettings.Scope.UserScope, QSettings.Scope.SystemScope):
        QSettings.setPath(QSettings.Format.IniFormat, scope, str(settings))
    class ProfileSettings(QSettings):
        def __init__(self, *args, **kwargs):
            # The organization/application overload always chooses NativeFormat,
            # even after setDefaultFormat(). Select INI explicitly for it.
            if args and isinstance(args[0], str) and (len(args) == 1 or isinstance(args[1], str)):
                super().__init__(QSettings.Format.IniFormat, QSettings.Scope.UserScope, *args, **kwargs)
            else:
                super().__init__(*args, **kwargs)
    QtCore.QSettings = ProfileSettings
    del arguments[index:index + 2]
    return root
