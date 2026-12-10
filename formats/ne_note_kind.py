"""Read the user-facing note kind from an opened note file."""
from functools import lru_cache
from pathlib import Path
from zipfile import BadZipFile, ZipFile


WHITEBOARD_LABEL = '白板'
PAGED_LABEL = '普通笔记'
PDF_LABEL = 'PDF'
UNKNOWN_LABEL = '未知类型'


def read_note_kind(path):
    """Return whiteboard/paged/pdf/unknown without modifying the archive."""
    value = Path(path)
    try:
        info = value.stat()
    except OSError:
        return 'unknown'
    return _read_note_kind_cached(str(value), value.suffix.lower(),
                                  info.st_mtime_ns, info.st_size)


@lru_cache(maxsize=2048)
def _read_note_kind_cached(path, suffix, _mtime_ns, _size):
    value = Path(path)
    if not value.is_file() or suffix not in ('.ntb', '.note', '.pdf'):
        return 'unknown'
    if suffix == '.pdf':
        return 'pdf'
    if suffix == '.note':
        try:
            with ZipFile(value) as archive:
                return 'paged' if any(name.endswith('Session.plist')
                                      for name in archive.namelist()) else 'unknown'
        except (BadZipFile, OSError):
            return 'unknown'
    try:
        with ZipFile(value) as archive:
            bundle = archive.read('noteBundle')
        from formats.ne_whiteboard import PAGED, PAGELESS, WHITEBOARD, layout_mode
        mode = layout_mode(bundle)
        if mode == WHITEBOARD:
            return 'whiteboard'
        if mode in (PAGED, PAGELESS):
            return 'paged'
        return 'unknown'
    except (BadZipFile, KeyError, OSError, ValueError, TypeError):
        return 'unknown'


def note_kind_label(kind):
    return {
        'whiteboard': WHITEBOARD_LABEL,
        'paged': PAGED_LABEL,
        'pdf': PDF_LABEL,
    }.get(kind, UNKNOWN_LABEL)
