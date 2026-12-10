"""Bounded diagnostic events; never serialize user text or frame values."""
import atexit
import contextvars
import dis
import faulthandler
import functools
import inspect
import itertools
import json
import os
from pathlib import Path
import queue
import re
import sys
import threading
import time
import uuid
import warnings
import zipfile

VERSION = '0.8.1-Beta'
ROOT = Path(__file__).resolve().parents[1]
try:
    _APPLICATION_SOURCES = frozenset(json.loads((ROOT/'assets'/'diagnostic_sources.json').read_text('utf8')))
except (OSError, ValueError):
    _APPLICATION_SOURCES = frozenset()
LEVELS = {'TRACE': 5, 'DEBUG': 10, 'INFO': 20, 'WARNING': 30, 'ERROR': 40, 'CRITICAL': 50}
_modules = frozenset()
_mode = 'normal'
_level = 'INFO'
_user_level = 'INFO'
_service = None
_detail = False
_generation = 0
_local = threading.local()
_operation = contextvars.ContextVar('diagnostic_operation', default=None)
_ids = itertools.count(1)
_cache = {}
_previous_sys = None
_previous_threads = None
_hooks = {}
_crash_handle = None
_developer = False
_capture_timer = None
_error_dialog_pending = False
_capture_started = None
_capture_deadline = None


def developer_enabled():
    return _developer


def require_developer():
    if not _developer:
        raise PermissionError('请先在设置中开启开发者模式')


def set_developer(enabled, *, remember=False, settings=None):
    """A local feature guard, not an operating-system security boundary."""
    global _developer, _level, _modules, _mode
    if not enabled:
        stop_detailed()
        restore_user_level(settings)
        _level, _modules, _mode = _user_level, frozenset(), 'normal'
    _developer = bool(enabled)
    if enabled and settings is not None:
        _level = load_level(settings)
    if settings is not None or remember:
        if settings is None:
            from PyQt6.QtCore import QSettings
            settings = QSettings('NotabilityEditor', 'Display')
        settings.setValue('developer/remember', bool(enabled and remember))
        settings.sync()
    emit('developer_mode_changed', critical=True, enabled=_developer)


def restore_developer(settings):
    # CLI takes precedence; remembered access never restores active tracing.
    if not _developer and settings.value('developer/remember', False, type=bool):
        set_developer(True, remember=True, settings=settings)


def open_log_directory():
    require_developer()
    from PyQt6.QtCore import QUrl
    from PyQt6.QtGui import QDesktopServices
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(log_directory())))


def recent_events(limit=300):
    require_developer()
    if _service is None:
        return []
    from collections import deque
    records = deque(maxlen=max(1, min(limit, 1000)))
    # Bounded tail from the newest volume; never scan all logs on a UI timer.
    with _service.io_lock:
        paths = sorted(_service.directory.glob(_service.prefix+'-*.jsonl'))
        if paths:
            with paths[-1].open('rb') as stream:
                stream.seek(max(0, paths[-1].stat().st_size-524288))
                if stream.tell():
                    stream.readline()
                for line in stream:
                    try:
                        records.append(json.loads(line))
                    except ValueError:
                        pass
    return list(records)


def _lease(path):
    """OS releases this byte lock even after a crash; no PID-reuse assumptions."""
    handle = path.open('a+b')
    try:
        if handle.tell() == 0:
            handle.write(b'0')
            handle.flush()
        handle.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return handle
    except OSError:
        handle.close()
        return None


def log_directory():
    from platform_integration.ne_paths import log_directory as directory
    return directory()


class Journal:
    """One writer owns files; producers never wait for disk or queue capacity."""
    def __init__(self, directory, capacity=32768, file_bytes=10*1024*1024, total_bytes=100*1024*1024):
        self.directory = Path(directory)
        self.session = uuid.uuid4().hex
        self.prefix = f'session-{os.getpid()}-{self.session}'
        self.filtered = self.sampled = self.coalesced = 0
        self.bytes_written = 0
        self.sample_first_ns = self.sample_last_ns = None
        self.started_ns = time.perf_counter_ns()
        self.event_ids = itertools.count(1)
        self.events = queue.Queue(maxsize=capacity)
        self.controls = queue.Queue(maxsize=256)
        self.file_bytes = max(512, file_bytes)
        self.total_bytes = max(self.file_bytes, total_bytes)
        self.dropped = self.control_dropped = self.write_errors = self.pruned_files = self.written = 0
        self.loss_first_ns = None
        self.loss_last_ns = None
        self.sequence = self.size = 0
        self.handle = None
        self.lease = None
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            self.lease = _lease(self.directory/(self.prefix+'.lease'))
        except OSError:
            self.write_errors += 1
        self.io_lock = threading.RLock()
        self.closed = False
        self.closing = threading.Event()
        self.drained = threading.Event()
        self.thread = threading.Thread(target=self._run, name='DiagnosticWriter', daemon=True)
        self.thread.start()

    def emit(self, event, critical=False):
        if self.closed or self.closing.is_set():
            return
        self.drained.clear()
        event = dict(event, schema=2, session_id=self.session, time_ns=time.time_ns(),
                     monotonic_ns=time.perf_counter_ns(), thread_id=threading.get_ident(),
                     event_id=next(self.event_ids), version=VERSION)
        event.setdefault('level', 'INFO')
        event.setdefault('code', event.get('event', 'unknown').upper())
        event.setdefault('operation_id', _operation.get())
        event.setdefault('priority', 'reserved' if critical else 'normal')
        try:
            (self.controls if critical else self.events).put_nowait(event)
        except queue.Full:
            self.loss_last_ns = time.perf_counter_ns()
            if self.loss_first_ns is None:
                self.loss_first_ns = self.loss_last_ns
            if critical:
                self.control_dropped += 1
            else:
                self.dropped += 1

    def status(self):
        return dict(session_id=self.session, detailed=_detail, dropped=self.dropped,
                    bytes_written=self.bytes_written,
                    mode=_mode, level=_level, modules=sorted(_modules), filtered=self.filtered,
                    sampled=self.sampled, coalesced=self.coalesced,
                    sample_first_ns=self.sample_first_ns, sample_last_ns=self.sample_last_ns,
                    elapsed_seconds=(time.perf_counter_ns()-self.started_ns)/1e9,
                    control_dropped=self.control_dropped, write_errors=self.write_errors,
                    pruned_files=self.pruned_files, written=self.written,
                    pending=self.events.qsize()+self.controls.qsize(), complete=False,
                    loss_first_ns=self.loss_first_ns, loss_last_ns=self.loss_last_ns,
                    scope='application Python; attached threads only',
                    limitation='buffered tail may be lost at forced termination')

    def _append(self, record):
        record.setdefault('session_id', self.session)
        record.setdefault('event_id', next(self.event_ids))
        record.setdefault('time_ns', time.time_ns())
        record.setdefault('monotonic_ns', time.perf_counter_ns())
        record.setdefault('thread_id', threading.get_ident())
        record.setdefault('operation_id', None)
        record.setdefault('schema', 2)
        record.setdefault('level', 'WARNING' if record.get('event') == 'integrity' else 'INFO')
        record.setdefault('code', record.get('event', 'unknown').upper())
        record.setdefault('version', VERSION)
        data = (json.dumps(record, ensure_ascii=True, separators=(',', ':'))+'\n').encode('utf8')
        try:
            if self.handle is None or self.size + len(data) > self.file_bytes:
                if self.handle:
                    self.handle.close()
                self.sequence += 1
                self.handle = (self.directory / f'{self.prefix}-{self.sequence:05}.jsonl').open('xb')
                self.size = 0
            self.handle.write(data)
            self.bytes_written += len(data)
            self.size += len(data)
            self.written += 1
        except (OSError, ValueError):
            self.write_errors += 1
            if self.handle:
                try:
                    self.handle.close()
                except OSError:
                    pass
            self.handle = None

    def _prune(self):
        try:
            files = sorted(self.directory.glob(self.prefix+'-*.jsonl'))
            total = sum(p.stat().st_size for p in files)
            for path in files[:-1]:
                if total <= self.total_bytes:
                    break
                size = path.stat().st_size
                path.unlink()
                total -= size
                self.pruned_files += 1
            self._prune_history()
        except OSError:
            self.write_errors += 1

    def _prune_history(self, clear=False):
        # Never delete an active instance's files. With several active instances
        # the aggregate can exceed the cap until those instances close.
        recognized = re.compile(r'(?:session|v\d+)-\d+-[0-9a-f]{32}')
        leases=[]
        for path in self.directory.glob('*.lease'):
            if recognized.fullmatch(path.stem):
                try:leases.append((path.stat().st_mtime,path))
                except FileNotFoundError:pass
        files=[]
        for _,path in leases:
            files.extend(self.directory.glob(path.stem+'-*.jsonl'))
            crash=path.with_suffix('.crash')
            if crash.exists():files.append(crash)
        total = 0
        for path in files:
            try:
                total += path.stat().st_size
            except FileNotFoundError:
                pass  # Another active instance may rotate its own file now.
        for _,lease_path in sorted(leases):
            if not clear and total <= self.total_bytes:
                break
            if lease_path.stem == self.prefix:
                continue
            lease = _lease(lease_path)
            if lease is None:
                continue
            try:
                for path in self.directory.glob(lease_path.stem+'-*.jsonl'):
                    size = path.stat().st_size
                    path.unlink()
                    total -= size
                    self.pruned_files += 1
                crash = lease_path.with_suffix('.crash')
                if crash.exists():
                    total -= crash.stat().st_size
                    crash.unlink()
            finally:
                lease.close()
            # Keep the empty lock inode to avoid a concurrent opener locking a
            # deleted/re-created inode. It contains no user data.

    def _run(self):
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
        except OSError:
            self.write_errors += 1
        previous = None
        while not self.closing.is_set() or not self.events.empty() or not self.controls.empty():
            batch = []
            for source in (self.controls, self.events):
                for _ in range(256):
                    try:
                        batch.append(source.get_nowait())
                    except queue.Empty:
                        break
            with self.io_lock:
                grouped = {}
                retained = []
                for record in batch:
                    if record.get('level') in ('DEBUG', 'WARNING') and record.get('priority') != 'reserved':
                        key = json.dumps({k:v for k,v in record.items() if k not in
                            ('event_id','time_ns','monotonic_ns','repeat_count','last_monotonic_ns')}, sort_keys=True)
                        previous_record = grouped.get(key)
                        if previous_record is not None:
                            previous_record['repeat_count'] = previous_record.get('repeat_count', 1)+1
                            previous_record['last_monotonic_ns'] = record['monotonic_ns']
                            self.coalesced += 1
                            continue
                        grouped[key] = record
                    retained.append(record)
                for record in retained:
                    self._append(record)
                self._prune()
                counts = (self.dropped, self.control_dropped, self.write_errors, self.pruned_files)
                if counts != previous:
                    self._append(dict(event='integrity', **self.status()))
                    previous = counts
                if self.handle:
                    try:
                        self.handle.flush()
                    except OSError:
                        self.write_errors += 1
            if self.events.empty() and self.controls.empty():
                self.drained.set()
            if not batch:
                if self.closing.is_set():
                    break
                self.closing.wait(.05)
        self._append(dict(event='session_end', **self.status(), clean_shutdown=True))
        if self.handle:
            try:
                self.handle.close()
            except OSError:
                self.write_errors += 1
        self.closed = True
        if self.lease:
            self.lease.close()

    def flush(self, timeout=3):
        return self.drained.wait(timeout)

    def close(self):
        self.closing.set()
        self.thread.join(3)


def emit(event, critical=False, **fields):
    if _service:
        trace = event in ('call', 'return', 'suspend', 'resume')
        level = fields.pop('level', None) or ('TRACE' if trace else
            'ERROR' if event == 'exception' or fields.get('outcome') == 'failed' else
            'WARNING' if event in ('python_warning', 'crash_capture_unavailable', 'suspended_identity_limit') else 'INFO')
        # Mandatory lifecycle/integrity boundaries survive presentation thresholds.
        if not critical and not trace and LEVELS[level] < LEVELS[_level]:
            _service.filtered += 1
            return
        if (trace or level == 'DEBUG') and ((trace and not _detail) or (_modules and not any(
                str(fields.get('module') or fields.get('source') or '').replace('/', '.').startswith(m) for m in _modules))):
            _service.filtered += 1
            return
        # Reserve ordinary capacity for DEBUG/INFO; tracing never waits on the UI.
        if trace and not critical and _service.events.qsize() >= min(8192, _service.events.maxsize//2):
            _service.sampled += 1
            _service.sample_last_ns = time.perf_counter_ns()
            if _service.sample_first_ns is None:
                _service.sample_first_ns = _service.sample_last_ns
            return
        _service.emit(dict(event=event, level=level, **fields), critical or LEVELS[level] >= 40)


def configure(mode='normal', level=None, modules=()):
    """Modes are session presets; the severity threshold remains a separate control."""
    global _mode, _modules
    require_developer()
    if mode not in ('normal', 'troubleshoot', 'deep'):
        raise ValueError('未知采集模式')
    allowed = {'main', 'core', 'editing', 'rendering', 'formats', 'images', 'ui', 'settings'}
    selected = frozenset(modules)
    if not selected <= allowed:
        raise ValueError('未知模块')
    if mode != 'deep':
        stop_detailed()
    _modules = selected
    set_level(level or ('INFO' if mode == 'normal' else 'DEBUG'))
    if mode == 'deep':
        start_detailed()
    _mode = mode
    emit('configuration_changed', critical=True, mode=mode, modules=sorted(selected), threshold=_level)


def _location(code):
    if code in _cache:
        return _cache[code]
    try:
        filename = code.co_filename.replace('\\','/')
        if getattr(sys,'frozen',False) and not Path(filename).is_absolute():
            # PyInstaller stores application co_filename relative to its PYZ.
            # Never resolve it against a user's working directory.
            if filename not in _APPLICATION_SOURCES:
                if len(_cache) >= 8192:
                    _cache.clear()
                _cache[code] = None
                return None
            relative = Path(filename)
        else:
            relative = Path(filename).resolve().relative_to(ROOT)
        value = None if relative.parts[0] not in {
            'main.py', 'core', 'document_core', 'editing', 'formats', 'images',
            'import_export', 'pages', 'platform_integration', 'rendering', 'runtime',
            'settings', 'ui', 'tools'
        } else (relative.as_posix(), code.co_qualname, code.co_firstlineno)
    except (ValueError, OSError):
        value = None
    if len(_cache) >= 8192:
        _cache.clear()
    _cache[code] = value
    return value


def _state():
    if getattr(_local, 'generation', None) != _generation:
        _local.generation = _generation
        _local.stack = []
        _local.suspended = {}
        _local.thread_kind = 'main' if threading.current_thread() is threading.main_thread() else 'worker'
    return _local


def _profile(frame, event, arg):
    if not _detail:
        if sys.getprofile() is _profile:
            sys.setprofile(getattr(_local, 'prior_profile', None))
        return
    if event not in ('call', 'return'):
        return
    location = _location(frame.f_code)
    if location is None:
        return
    state = _state()
    key = id(frame)  # Identity only; never retain frames or argument values.
    now = time.perf_counter_ns()
    if event == 'call':
        suspended = state.suspended.pop(key, None)
        # A discarded generator can free its frame address. Initial entry is
        # distinguished from resume by CPython's suspended instruction offset.
        if not (0 <= frame.f_lasti < len(frame.f_code.co_code)-1 and
                dis.opname[frame.f_code.co_code[frame.f_lasti]] == 'RESUME' and
                frame.f_code.co_code[frame.f_lasti+1] != 0):
            suspended = None
        call_id = suspended[0] if suspended else next(_ids)
        parent = state.stack[-1][1] if state.stack else None
        state.stack.append((key, call_id, now, _operation.get()))
        emit('resume' if suspended else 'call', critical=location[1].endswith('.run'), call_id=call_id, parent_call_id=parent,
             operation_id=_operation.get(), source=location[0], function=location[1], line=location[2],
             module=location[0].removesuffix('.py').replace('/','.'), thread_kind=state.thread_kind)
    else:
        if not state.stack or state.stack[-1][0] != key:
            return
        _, call_id, started, operation_id = state.stack.pop()
        suspended = bool(frame.f_code.co_flags & (inspect.CO_GENERATOR | inspect.CO_COROUTINE | inspect.CO_ASYNC_GENERATOR)) and (
            0 <= frame.f_lasti < len(frame.f_code.co_code) and
            dis.opname[frame.f_code.co_code[frame.f_lasti]] in ('YIELD_VALUE', 'YIELD_FROM'))
        if suspended:
            if len(state.suspended) >= 4096:
                state.suspended.clear()
                emit('suspended_identity_limit', critical=True)
            state.suspended[key] = (call_id,)
        emit('suspend' if suspended else 'return', critical=location[1].endswith('.run'), call_id=call_id, operation_id=operation_id,
             source=location[0], module=location[0].removesuffix('.py').replace('/','.'),
             elapsed_ms=(now-started)/1e6, outcome='unknown')


def detailed_enabled():
    return _detail


def start_detailed(duration_seconds=300):
    global _detail, _generation, _previous_sys, _previous_threads, _mode
    global _capture_timer, _capture_started, _capture_deadline
    require_developer()
    if not 0 < duration_seconds <= 1800:
        raise ValueError('采集时长应在 1 到 1800 秒之间')
    if _detail:
        return
    if _service is None:
        install()
    _generation += 1
    _previous_sys = sys.getprofile()
    _previous_threads = threading.getprofile()
    if _previous_sys not in (None, _profile) or _previous_threads not in (None, _profile):
        raise RuntimeError('已有其他分析器，请关闭后重试')
    _detail = True
    _mode = 'deep'
    _capture_started = time.monotonic()
    _capture_deadline = _capture_started + duration_seconds
    generation = _generation
    def expired():
        if _detail and generation == _generation:
            stop_detailed()
    _capture_timer = threading.Timer(duration_seconds, expired)
    _capture_timer.daemon = True
    _capture_timer.start()
    _local.prior_profile = None
    emit('diagnostics_start', critical=True, generation=_generation,
         existing_threads_may_be_missing=True, scope='application Python; no arguments or values')
    threading.setprofile(_profile)
    sys.setprofile(_profile)


def stop_detailed():
    global _detail, _mode, _capture_timer, _capture_started, _capture_deadline
    if _capture_timer:
        _capture_timer.cancel()
        _capture_timer = None
    _capture_started = _capture_deadline = None
    if not _detail:
        return
    _detail = False
    _mode = 'normal' if _level == 'INFO' else 'troubleshoot'
    if sys.getprofile() is _profile:
        sys.setprofile(_previous_sys)
    if threading.getprofile() is _profile:
        threading.setprofile(_previous_threads)
    emit('diagnostics_stop', critical=True, unfinished_calls_possible=True)


def attach_thread():
    previous = sys.getprofile()
    _local.prior_profile = previous if previous is not _profile else None
    if _detail and previous in (None, _profile):
        sys.setprofile(_profile)
        emit('thread_attached', critical=True, thread_kind='worker')
    return previous


def detach_thread(previous):
    if sys.getprofile() is _profile:
        sys.setprofile(previous)


def operation(name):
    """Developer-supplied labels. Returning means boundary completion, not task success."""
    def decorate(function):
        try:
            signature = inspect.signature(function)
        except (TypeError, ValueError):
            signature = None
        @functools.wraps(function)
        def wrapped(*args, **kwargs):
            operation_id = next(_ids)
            token = _operation.set(operation_id)
            started = time.perf_counter_ns()
            emit('operation_start', critical=True, name=name, operation_id=operation_id,
                 parent_operation_id=token.old_value if token.old_value is not contextvars.Token.MISSING else None)
            outcome = 'returned'
            call_args = args
            # QAction.triggered passes a trailing checked bool because this
            # wrapper accepts *args. Do not forward it to zero-argument slots.
            if signature is not None and args and isinstance(args[-1], bool):
                try:
                    signature.bind(*args, **kwargs)
                except TypeError:
                    try:
                        signature.bind(*args[:-1], **kwargs)
                    except TypeError:
                        pass
                    else:
                        call_args = args[:-1]
            try:
                return function(*call_args, **kwargs)
            except BaseException as exc:
                outcome = 'failed'
                exception(name, exc)
                raise
            finally:
                emit('operation_end', critical=True, name=name, operation_id=operation_id,
                     elapsed_ms=(time.perf_counter_ns()-started)/1e6, outcome=outcome)
                _operation.reset(token)
        return wrapped
    return decorate


def gesture(mode):
    """Carry an explicit gesture ID across separate GUI events without leaking context."""
    def decorate(function):
        @functools.wraps(function)
        def wrapped(self, *args, **kwargs):
            if _service is None:
                return function(self, *args, **kwargs)
            identifier = getattr(self, '_diagnostic_gesture', None)
            if mode == 'begin':
                identifier = next(_ids)
                self._diagnostic_gesture = identifier
                emit('operation_start', critical=True, name='gesture', operation_id=identifier)
            token = _operation.set(identifier)
            try:
                return function(self, *args, **kwargs)
            except BaseException as exc:
                exception('gesture', exc)
                raise
            finally:
                _operation.reset(token)
                if mode == 'end' and identifier is not None:
                    emit('operation_end', critical=True, name='gesture', operation_id=identifier, outcome='returned')
                    self._diagnostic_gesture = None
        return wrapped
    return decorate


def current_level():
    return _level


def load_user_level(settings=None):
    if settings is None:
        from PyQt6.QtCore import QSettings
        settings = QSettings('NotabilityEditor', 'Display')
    value = str(settings.value('user/log_level', 'INFO')).upper()
    return value if value in LEVELS else 'INFO'


def user_level():
    return _user_level


def restore_user_level(settings=None):
    global _user_level, _level
    _user_level = load_user_level(settings)
    if not _developer:
        _level = _user_level


def set_user_level(value, settings=None):
    """Ordinary severity preference; never enables tracing or developer access."""
    global _user_level, _level
    if value not in LEVELS:
        raise ValueError('未知日志级别')
    if settings is None:
        from PyQt6.QtCore import QSettings
        settings = QSettings('NotabilityEditor', 'Display')
    settings.setValue('user/log_level', value)
    settings.sync()
    _user_level = value
    if not _developer:
        _level = value
    emit('user_level_changed', critical=True, threshold=value)


def load_level(settings=None):
    if not _developer:
        return load_user_level(settings)
    if settings is None:
        from PyQt6.QtCore import QSettings
        settings = QSettings('NotabilityEditor', 'Display')
    value = str(settings.value('developer/log_level', 'INFO')).upper()
    return value if value in LEVELS else 'INFO'


def set_level(value, settings=None):
    global _level
    require_developer()
    if value not in LEVELS:
        raise ValueError('未知日志级别')
    if settings is None:
        from PyQt6.QtCore import QSettings
        settings = QSettings('NotabilityEditor', 'Display')
    settings.setValue('developer/log_level', value)
    settings.sync()
    _level = value
    emit('level_changed', critical=True, threshold=value)


def message(level, text):
    if LEVELS.get(level, 20) >= LEVELS[_level]:
        frame = sys._getframe(1)
        while frame.f_back is not None and frame.f_globals.get('__name__') == __name__:
            frame = frame.f_back
        location = _location(frame.f_code)
        emit('message', critical=LEVELS.get(level, 20)>=40, level=level,
             source=location[0] if location else None, function=location[1] if location else None,
             module=location[0].removesuffix('.py').replace('/','.') if location else None,
             line=frame.f_lineno, text_omitted=True)


def info(text):
    message('INFO', text)


def error(text):
    message('ERROR', text)


def critical(text):
    message('CRITICAL', text)


def debug(text):
    message('DEBUG', text)


def warning(text):
    message('WARNING', text)


def stage(name):
    frame = sys._getframe(1)
    location = _location(frame.f_code)
    _local.stage = (location[0], frame.f_lineno) if location else None
    if LEVELS[_level] <= 20:
        emit('stage', source=location[0] if location else None, line=frame.f_lineno,
             operation_id=_operation.get())


def exception(context, exc, traceback=None):
    locations = []
    tb = traceback if traceback is not None else exc.__traceback__
    while tb is not None:
        position = _location(tb.tb_frame.f_code)
        if position:
            locations.append(dict(source=position[0], function=position[1], line=tb.tb_lineno))
        tb = tb.tb_next
    emit('exception', critical=True, error_type=type(exc).__name__ if type(exc).__module__=='builtins' else 'ApplicationError',
         locations=locations[-32:], operation_id=_operation.get(), stage=getattr(_local,'stage',None), text_omitted=True)


def dump_stacks():
    require_developer()
    frames = sys._current_frames()
    for thread_id, frame in frames.items():
        locations = []
        while frame is not None:
            position = _location(frame.f_code)
            if position:
                locations.append(dict(source=position[0], function=position[1], line=frame.f_lineno))
            frame = frame.f_back
        emit('stack_snapshot', critical=True, sampled_thread_id=thread_id, locations=locations[:64])
    del frames


def _uncaught(kind, value, tb):
    global _error_dialog_pending
    exception('uncaught', value, tb)
    if _error_dialog_pending:
        return
    try:
        from PyQt6.QtCore import QTimer
        from PyQt6.QtWidgets import QApplication
        application = QApplication.instance()
        if application is None:
            return
        _error_dialog_pending = True
        QTimer.singleShot(0, lambda: _show_uncaught_dialog(application))
    except Exception:
        _error_dialog_pending = False


def _show_uncaught_dialog(application):
    """Never start a modal loop while another modal dialog owns the input state."""
    global _error_dialog_pending
    try:
        from PyQt6.QtWidgets import QMessageBox
        if application.activeModalWidget() is not None:
            return
        QMessageBox.critical(None, 'NotabilityEditor 运行异常',
            '程序捕获到一个错误。可通过“设置 → 帮助与反馈”导出问题报告。')
    except Exception:
        pass
    finally:
        _error_dialog_pending = False


def _thread_uncaught(args):
    exception('thread_uncaught', args.exc_value)


def _warning(*args, **kwargs):
    emit('python_warning', critical=True, text_omitted=True)


def _qt_message(kind, context, text):
    severity={0:'DEBUG',1:'WARNING',2:'ERROR',3:'CRITICAL',4:'INFO'}.get(int(kind.value),'INFO')
    if LEVELS[severity]>=LEVELS[_level]:
        emit('qt_message', critical=LEVELS[severity]>=40, kind=int(kind.value), level=severity, text_omitted=True)


def install(directory=None, *, qt=True):
    global _service, _crash_handle, _level
    if _service is not None:
        return
    _service = Journal(directory if directory is not None else log_directory())
    emit('session_start', critical=True, version=VERSION, platform=sys.platform,
         frozen=bool(getattr(sys,'frozen',False)))
    try:
        _service.directory.mkdir(parents=True, exist_ok=True)
        _crash_handle = (_service.directory / (_service.prefix+'.crash')).open('xb')
        # A Windows UIAutomation COM exception can enter the native handler
        # without a usable Python frame on another thread. Walking every
        # thread in that context caused PyCode_Addr2Line(NULL) in Python 3.11.
        # Keep current-thread crash capture; explicit developer snapshots
        # still use sys._current_frames() outside the exception handler.
        faulthandler.enable(file=_crash_handle, all_threads=sys.platform != 'win32')
    except (OSError, RuntimeError):
        emit('crash_capture_unavailable', critical=True)
    for owner, name, hook in ((sys,'excepthook',_uncaught), (threading,'excepthook',_thread_uncaught),
                              (warnings,'showwarning',_warning)):
        _hooks[(owner.__name__,name)] = getattr(owner,name)
        setattr(owner,name,hook)
    if qt:
        configure_qt()


def configure_qt():
    global _level
    if 'qt' not in _hooks:
        from PyQt6.QtCore import qInstallMessageHandler
        _hooks['qt'] = qInstallMessageHandler(_qt_message)
        restore_user_level()
        _level = load_level()


def status():
    result = _service.status() if _service else dict(detailed=False, unavailable=True)
    result.update(developer=_developer,
        capture_elapsed=max(0, time.monotonic()-_capture_started) if _capture_started else 0,
        capture_remaining=max(0, _capture_deadline-time.monotonic()) if _capture_deadline else 0)
    return result


def export_bundle(destination):
    """Export current session only. Raw crash dumps may contain paths and are excluded."""
    require_developer()
    if _service is None:
        raise RuntimeError('日志尚未启动')
    drained = _service.flush()
    snapshot = dict(status(), drained=drained)
    with _service.io_lock, zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('manifest.json', json.dumps(dict(version=VERSION, **snapshot,
            raw_crash_excluded=True, session_selection='current session only', schema=2,
            build_commit='unavailable; correlate version with external build manifest',
            filtered_definition='excluded by configuration', sampled_definition='trace budget limit',
            coalesced_definition='same code/location/operation/thread within one writer batch',
            privacy='No arguments, values, note text or filenames. Review before sharing.'), indent=2))
        all_records = []
        for path in sorted(_service.directory.glob(_service.prefix+'-*.jsonl')):
            records = []
            for line in path.read_text(encoding='utf8').splitlines():
                try:
                    record = json.loads(line)
                    if record.get('session_id') == _service.session:
                        records.append(json.dumps(record))
                        all_records.append(record)
                except (ValueError, TypeError):
                    continue
            archive.writestr(path.name, '\n'.join(records)+'\n')
        from infrastructure.ne_diagnostic_report import write_report
        write_report(archive, all_records, snapshot)
    return snapshot


def clear_logs():
    """Only clear this instance's session; never remove another instance's files."""
    require_developer()
    if _service is None:
        return
    stop_detailed()
    _service.flush()
    with _service.io_lock:
        if _service.handle:
            _service.handle.close()
            _service.handle = None
        for path in _service.directory.glob(_service.prefix+'-*.jsonl'):
            path.unlink()
        _service.pruned_files += 1
        _service._prune_history(clear=True)
    emit('logs_cleared', critical=True)


def shutdown():
    global _service, _crash_handle, _developer, _level, _modules, _mode
    stop_detailed()
    if _service:
        _service.close()
        _service = None
    for owner, name, hook in ((sys,'excepthook',_uncaught), (threading,'excepthook',_thread_uncaught),
                              (warnings,'showwarning',_warning)):
        key = (owner.__name__,name)
        if getattr(owner,name) is hook and key in _hooks:
            setattr(owner,name,_hooks.pop(key))
    if 'qt' in _hooks:
        from PyQt6.QtCore import qInstallMessageHandler
        qInstallMessageHandler(_hooks.pop('qt'))
    if _crash_handle:
        faulthandler.disable()
        _crash_handle.close()
        _crash_handle = None
    _developer, _level, _modules, _mode = False, 'INFO', frozenset(), 'normal'


def export_problem_report(destination, description=''):
    """Allowlist ordinary records and fields, including after a developer session.

    User prose is deliberately written only to feedback.txt, never emitted.
    """
    import html
    if _service is None:
        raise RuntimeError('日志尚未启动')
    drained = _service.flush()
    events = {'session_start', 'session_end', 'message', 'exception', 'python_warning',
              'qt_message', 'operation_start', 'operation_end', 'worker_outcome', 'integrity'}
    fields = {'event', 'schema', 'code', 'version', 'time_ns', 'monotonic_ns', 'event_id',
              'session_id', 'level', 'operation_id', 'parent_operation_id', 'outcome',
              'elapsed_ms', 'error_type', 'text_omitted', 'repeat_count', 'last_time_ns',
              'dropped', 'control_dropped', 'write_errors', 'sampled', 'filtered'}
    selected = []
    with _service.io_lock:
        for path in sorted(_service.directory.glob(_service.prefix+'-*.jsonl')):
            for line in path.read_text('utf8').splitlines():
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if (record.get('session_id') == _service.session and record.get('event') in events
                        and LEVELS.get(record.get('level'), 0) >= LEVELS['INFO']):
                    selected.append({k: v for k, v in record.items() if k in fields})
    selected.sort(key=lambda r: (r.get('monotonic_ns', 0), r.get('event_id', 0)))
    manifest = dict(kind='user_problem_report', schema=1, version=VERSION,
        session_id=_service.session, platform=sys.platform, event_count=len(selected),
        drained=drained, complete=False, developer_details_excluded=True,
        limitations='Current retained session only; buffered or pruned events may be absent.')
    rows = ''.join('<tr>'+''.join('<td>'+html.escape(str(r.get(k,'')))+'</td>'
        for k in ('event','level','error_type','outcome','elapsed_ms'))+'</tr>' for r in selected[-300:])
    summary = ('<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" '
        'content="default-src \'none\'; style-src \'unsafe-inline\'">'
        '<title>问题报告</title><style>body{font:16px sans-serif;max-width:900px;margin:40px auto}'
        'td,th{padding:8px;text-align:left;border-bottom:1px solid #ddd}</style>'
        '<h1>NotabilityEditor 问题报告</h1><p>'+VERSION+'</p>'
        '<p>仅供本地查看；报告可能不完整。用户填写的说明单独保存在 feedback.txt。</p>'
        '<table><tr><th>事件</th><th>级别</th><th>错误类型</th><th>结果</th><th>耗时/ms</th></tr>'+rows+'</table>')
    with zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2))
        archive.writestr('events.jsonl', ''.join(json.dumps(r)+'\n' for r in selected))
        archive.writestr('feedback.txt', str(description)[:10000])
        archive.writestr('summary.html', summary)
    return manifest


atexit.register(shutdown)
