"""Immutable save inputs and local crash recovery, independent of the canvas.

The session baseline retains original assets for undo after structural saves.
Every NTB is rebuilt from that baseline plus cumulative edits, never from an
already rewritten archive. Recovery files are private application data.
"""
from infrastructure.ne_diagnostics import operation as diagnostic_operation
import copy
from document_core import SnapshotStore
from document_core.snapshot import FrozenDict
from collections import OrderedDict
from dataclasses import dataclass, fields
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import uuid
from zipfile import ZipFile

from infrastructure.ne_diagnostic_thread import DiagnosticQThread
from PyQt6.QtCore import QLockFile, QThread, pyqtSignal
from editing.ne_edits import Stroke
from formats.ne_loader import LoadCancelled


def recovery_root():
    from platform_integration.ne_paths import data_directory
    return data_directory() / 'recovery'


def file_stamp(path):
    try:
        stat = Path(path).stat()
        return (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    except FileNotFoundError:
        return None


@dataclass(frozen=True)
class SaveSnapshot:
    revision: int
    token: object
    image_digest: str
    native_digest: str
    data: dict


def capture(canvas, revision, thumbnail=None):
    """Called on the GUI thread after a gesture, with no live model references."""
    edits = canvas.edits
    core = edits.core if hasattr(edits, 'core') else edits
    store = getattr(canvas, '_save_snapshot_store', None)
    if store is None:
        store = canvas._save_snapshot_store = SnapshotStore()
    keys = tuple(edits.order) if hasattr(edits, 'order') else tuple(range(canvas.page_count))
    native = canvas.official_image_edits
    image_digest = canvas.image_layers._digest()
    native_digest = native.save_digest()
    ink_revision = (core.token, core.cursor, keys, getattr(canvas, 'page_edit_kind', None))
    hidden, added, plan = store.get('ink', ink_revision, lambda: (
        *edits.native_changes(), edits.page_plan() if hasattr(edits, 'page_plan') else None))
    def images():
        pages = canvas.image_layers.serialize(keys)
        return pages, canvas.image_layers.referenced_assets(pages)
    payload = store.get('images', (keys, image_digest), images)
    changes, locks, deletions, layers = store.get('native', native_digest, lambda: (
        native.changes, native.lock_changes,
        set(native.deletion_changes)|set(getattr(canvas,'sticky_connector_ids',()))|set(getattr(canvas,'rich_text_ids',())),
        native.layer_changes))
    data = FrozenDict(hidden=hidden, added=added, thumbnail=thumbnail, page_plan=plan,
                     image_payload=payload, native_image_changes=changes,
                     native_image_lock_changes=locks, native_image_deletions=deletions,
                     native_image_layer_changes=layers)
    return SaveSnapshot(revision, edits.token, image_digest, native_digest, data)


def _atomic_bytes(path, blob):
    descriptor, name = tempfile.mkstemp(prefix='.ne-snapshot-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(blob)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        from core.ne_durable import sync_directory
        sync_directory(path.parent)
    finally:
        Path(name).unlink(missing_ok=True)


def _encode(value, folder, cancelled):
    if cancelled():
        raise LoadCancelled()
    if isinstance(value, Stroke):
        import struct, base64
        def packed(points):
            if points is None: return None
            return base64.b64encode(b''.join(struct.pack('<dd', x, y) for x, y in points)).decode('ascii')
        values = {f.name: getattr(value, f.name) for f in fields(Stroke)}
        values['points'] = packed(value.points)
        values['outline'] = packed(value.outline)
        return {'type': 'stroke_binary', 'value': _encode(values, folder, cancelled)}
    if isinstance(value, bytes):
        digest = hashlib.sha256(value).hexdigest()
        path = folder / digest
        if not path.exists():
            _atomic_bytes(path, value)
        return {'type': 'blob', 'value': digest}
    if isinstance(value, dict):
        return {'type': 'dict', 'value': [[_encode(k, folder, cancelled), _encode(v, folder, cancelled)] for k, v in value.items()]}
    if isinstance(value, (tuple, list, set, frozenset)):
        return {'type': 'tuple' if isinstance(value, tuple) else 'set' if isinstance(value, (set, frozenset)) else 'list',
                'value': [_encode(v, folder, cancelled) for v in value]}
    if value is None or type(value) in (str, int, float, bool):
        return value
    raise TypeError('不支持的快照字段：' + type(value).__name__)


def _decode(value, folder):
    if not isinstance(value, dict):
        return value
    kind, data = value['type'], value['value']
    if kind == 'added_blocks':
        from editing.ne_delta_store import decode_blocks
        return decode_blocks(data, folder, _decode)
    if kind == 'blob':
        if len(data) != 64 or any(c not in '0123456789abcdef' for c in data):
            raise ValueError('恢复素材路径无效')
        blob = (folder / data).read_bytes()
        if hashlib.sha256(blob).hexdigest() != data:
            raise ValueError('恢复素材校验失败')
        return blob
    if kind == 'dict':
        return {_decode(k, folder): _decode(v, folder) for k, v in data}
    if kind == 'stroke_binary':
        import struct, base64
        values = _decode(data, folder)
        for name in ('points', 'outline'):
            blob = values[name]
            if blob is not None:
                blob = base64.b64decode(blob,validate=True)
                if len(blob) % 16: raise ValueError('恢复笔迹坐标长度无效')
                values[name] = tuple(struct.iter_unpack('<dd', blob))
        return Stroke(**values)
    if kind == 'stroke':
        return Stroke(**_decode(data, folder))
    constructors = {'tuple': tuple, 'list': list, 'set': set}
    return constructors[kind](_decode(v, folder) for v in data)


class SaveSession:
    def __init__(self, source, bundle):
        self.source = str(Path(source).resolve())
        self.bundle = bundle
        self.source_stamp = file_stamp(source)
        self.folder = recovery_root() / uuid.uuid4().hex
        self.folder.mkdir(parents=True)
        self.lock = QLockFile(str(self.folder / 'owner.lock'))
        if not self.lock.tryLock(0):
            raise OSError('无法创建编辑会话')
        self.baseline = self.folder / 'baseline.ntb'
        self.mutex = threading.RLock()
        self.revision = -1
        self.saved_revision = -1
        self.validation_cache = OrderedDict()
        from core.ne_archive_proof import ArchiveProofs
        from core.ne_parallel_zip import DeflateCache
        self.archive_proofs=ArchiveProofs()
        self.deflate_cache=DeflateCache()
        from editing.ne_delta_store import DeltaStore
        self.delta_store = DeltaStore()
        from editing.ne_checkpoint_db import CheckpointStore
        self.checkpoint_store = CheckpointStore(self.folder)
        self.closed = False

    def ensure_baseline(self, cancelled=lambda: False):
        with self.mutex:
            if self.closed:
                raise LoadCancelled()
            if self.baseline.exists():
                return str(self.baseline)
            if file_stamp(self.source) != self.source_stamp:
                raise ValueError('原文件已被外部修改；当前编辑仍保留，请另存或重新打开。')
            temporary = self.folder / 'baseline.tmp'
            try:
                with open(self.source, 'rb') as original, temporary.open('wb') as output:
                    while True:
                        if cancelled():
                            raise LoadCancelled()
                        chunk = original.read(4 * 1024 * 1024)
                        if not chunk:
                            break
                        output.write(chunk)
                    output.flush()
                    os.fsync(output.fileno())
                from core.ne_archive_proof import read_bundle
                from core.ne_save_work import session_validation
                with session_validation(self.validation_cache,self.archive_proofs,self.deflate_cache), ZipFile(temporary) as archive:
                    if read_bundle(archive,self.bundle) != self.bundle:
                        raise ValueError('原文件与打开时的笔记基准不一致，已停止保存。')
                if file_stamp(self.source) != self.source_stamp:
                    raise ValueError('建立保存基准时原文件发生变化，已停止保存。')
                os.replace(temporary, self.baseline)
            finally:
                temporary.unlink(missing_ok=True)
            return str(self.baseline)

    def persist(self, snapshot, target, cancelled=lambda: False):
        with self.mutex:
            self.ensure_baseline(cancelled)
            if snapshot.revision < self.revision or snapshot.revision <= self.saved_revision:
                return
            blobs = self.folder / 'blobs'
            blobs.mkdir(exist_ok=True)
            # Persist only new/changed 64-stroke blocks; publish the manifest
            # after all referenced blocks have been flushed durably.
            data = dict(snapshot.data)
            added = self.delta_store.encode_added(data.pop('added', ()), blobs,
                         _encode, _atomic_bytes, cancelled)
            encoded = _encode(data, blobs, cancelled)
            encoded['value'].append(['added', added])
            payload = dict(version=1, source=self.source, target=str(target),
                           revision=snapshot.revision, updated=datetime.now(timezone.utc).isoformat(),
                           data=encoded)
            if cancelled():
                raise LoadCancelled()
            from editing.ne_checkpoint_db import commit
            commit(self.folder, payload, store=self.checkpoint_store)
            marker = self.folder / 'snapshot.json'
            if not marker.exists():
                _atomic_bytes(marker, b'{"storage":"sqlite-v1"}')
            self.revision = snapshot.revision

    def saved(self, revision):
        with self.mutex:
            self.saved_revision=max(self.saved_revision,revision)
            # A newer recovery snapshot can already contain edits made while
            # the save worker was writing. Never remove that newer snapshot.
            if self.revision <= revision:
                (self.folder / 'snapshot.json').unlink(missing_ok=True)

    def close(self):
        with self.mutex:
            self.validation_cache.clear()
            self.archive_proofs.clear()
            self.deflate_cache.clear()
            self.checkpoint_store.close()
            self.closed = True
            self.lock.unlock()
            remove_recovery(self.folder)


class SnapshotWorker(DiagnosticQThread):
    failed = pyqtSignal(str)
    baseline_ready = pyqtSignal(str)
    durable = pyqtSignal(int)
    def __init__(self, session, snapshot, target, parent=None):
        super().__init__(parent)
        self.session, self.snapshot, self.target = session, snapshot, target
        self.stop = threading.Event()

    @diagnostic_operation('snapshot')
    def run(self):
        try:
            self.baseline_ready.emit(self.session.ensure_baseline(self.stop.is_set))
            self.session.persist(self.snapshot, self.target, self.stop.is_set)
            self.durable.emit(self.snapshot.revision)
        except LoadCancelled:
            pass
        except Exception as exc:
            self.failed.emit(str(exc))


def remove_recovery(folder):
    folder = Path(folder).resolve()
    root = recovery_root().resolve()
    if folder.parent != root or len(folder.name) != 32 or any(c not in '0123456789abcdef' for c in folder.name):
        raise ValueError('恢复目录不在应用专属空间')
    shutil.rmtree(folder)


@dataclass(frozen=True)
class RecoveryIssue:
    folder: Path
    reason: str


@dataclass
class RecoveryScan:
    entries: list
    issues: list


def _recovery_notice_key(payload):
    return {key: payload[key] for key in ('source', 'target', 'revision', 'updated')}


def dismiss_recovery_notices(entries):
    root = recovery_root().resolve()
    for folder, payload in entries:
        folder = Path(folder).resolve()
        if folder.parent != root or len(folder.name) != 32 or any(char not in '0123456789abcdef' for char in folder.name):
            raise ValueError('恢复目录不在应用专属空间')
        lock = QLockFile(str(folder / 'owner.lock'))
        if not lock.tryLock(0):
            if lock.error() == QLockFile.LockError.LockFailedError:
                continue
            raise OSError('无法保存恢复提醒状态，请检查目录权限。')
        try:
            notice = _recovery_notice_key(payload)
            if notice == _recovery_notice_key(_recovery_payload(folder)):
                _atomic_bytes(folder / 'dismissed-notice.json', json.dumps(notice).encode('utf-8'))
        finally:
            lock.unlock()


def scan_recoveries(*, startup_only=False):
    """Keep damaged sessions visible, separate from healthy recoverable edits."""
    result = RecoveryScan([], [])
    root = recovery_root()
    try:
        entries = list(root.glob('*/snapshot.json'))
    except OSError as exc:
        result.issues.append(RecoveryIssue(root, str(exc)))
        return result
    for entry in entries:
        lock = QLockFile(str(entry.parent / 'owner.lock'))
        if not lock.tryLock(0):
            if lock.error() != QLockFile.LockError.LockFailedError:
                result.issues.append(RecoveryIssue(entry.parent, '无法访问恢复会话锁，请检查目录权限。'))
            continue  # Another running editor owns this session.
        try:
            payload = _recovery_payload(entry.parent)
            _recovery_data(payload, entry.parent)
            with ZipFile(entry.parent / 'baseline.ntb') as archive:
                archive.read('noteBundle')
            if startup_only:
                try:
                    dismissed = json.loads((entry.parent / 'dismissed-notice.json').read_text(encoding='utf-8'))
                except (OSError, ValueError):
                    dismissed = None
                if dismissed == _recovery_notice_key(payload):
                    continue
            result.entries.append((entry.parent, payload))
        except Exception as exc:
            result.issues.append(RecoveryIssue(entry.parent, str(exc) or type(exc).__name__))
        finally:
            lock.unlock()
    result.entries.sort(key=lambda pair: pair[1]['updated'], reverse=True)
    return result


def pending_recoveries():
    """Compatibility list; UI uses scan_recoveries to also display failures."""
    return scan_recoveries().entries


def _recovery_payload(folder):
    payload = json.loads((folder / 'snapshot.json').read_text(encoding='utf-8'))
    if isinstance(payload, dict) and payload.get('storage') == 'sqlite-v1':
        from editing.ne_checkpoint_db import read
        payload = read(folder)
    if not isinstance(payload, dict) or payload.get('version') != 1:
        raise ValueError('不支持的恢复快照版本')
    if (any(not isinstance(payload.get(k), str) or not payload[k]
            for k in ('source', 'target', 'updated'))
            or type(payload.get('revision')) is not int or payload['revision'] < 0
            or 'data' not in payload):
        raise ValueError('恢复快照缺少必要信息或字段无效')
    if not (folder / 'baseline.ntb').is_file():
        raise ValueError('恢复基准文件 baseline.ntb 缺失或无法读取')
    return payload


def _recovery_data(payload, folder):
    data = _decode(payload['data'], folder / 'blobs')
    allowed = {'hidden', 'added', 'thumbnail', 'page_plan', 'image_payload',
               'native_image_changes', 'native_image_lock_changes',
               'native_image_deletions', 'native_image_layer_changes'}
    if (not isinstance(data, dict) or not {'hidden', 'added'} <= data.keys()
            or data.keys() - allowed
            or not isinstance(data['hidden'], (set, frozenset, list, tuple))
            or not isinstance(data['added'], (list, tuple))):
        raise ValueError('恢复快照的编辑数据无效')
    data.setdefault('thumbnail', None)
    return data


def read_recovery(folder):
    folder = Path(folder)
    return _recovery_data(_recovery_payload(folder), folder)
