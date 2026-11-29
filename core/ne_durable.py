"""Flush completed stages before publication; sync directory metadata on POSIX."""
import errno
import os
from pathlib import Path


def sync_directory(path):
    if os.name=='nt':return
    try:
        descriptor=os.open(str(Path(path)),os.O_RDONLY)
        try:os.fsync(descriptor)
        finally:os.close(descriptor)
        return True
    except OSError as exc:
        # Publication has already committed. Never report it as an untouched
        # original or roll back the in-memory saved revision after this point.
        from infrastructure.ne_diagnostics import emit
        emit('durability_warning',level='WARNING',code='DIRECTORY_SYNC_UNAVAILABLE',
             error_number=exc.errno)
        return False


def sync_file(path):
    # Windows CRT _commit requires a writable handle for FlushFileBuffers.
    with Path(path).open('r+b') as stream:os.fsync(stream.fileno())
