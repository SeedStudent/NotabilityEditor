"""Persistent platform paths, independent of QApplication and the working folder."""
import os
from pathlib import Path
import sys
import tempfile


def data_parent(*, platform=None, home=None, environ=None):
    platform = sys.platform if platform is None else platform
    home = Path.home() if home is None else Path(home)
    environ = os.environ if environ is None else environ
    if platform == 'darwin':
        return home / 'Library' / 'Application Support'
    if platform == 'win32':
        return Path(environ.get('LOCALAPPDATA') or tempfile.gettempdir())
    return Path(environ.get('XDG_DATA_HOME') or home / '.local' / 'share')


def data_directory():
    return data_parent() / 'NotabilityEditor'


def log_directory():
    if sys.platform == 'darwin':
        return Path.home() / 'Library' / 'Logs' / 'NotabilityEditor'
    return data_directory() / 'logs'


def install_directory():
    if sys.platform == 'darwin':
        return Path('/Applications')
    return data_parent() / 'Programs' / 'NotabilityEditor'


def application_bundle(executable=None):
    """Find the containing .app without assuming its location or display name."""
    executable = Path(sys.executable if executable is None else executable).resolve()
    for parent in executable.parents:
        if parent.suffix == '.app' and (parent / 'Contents' / 'Info.plist').is_file():
            return parent
    return None
