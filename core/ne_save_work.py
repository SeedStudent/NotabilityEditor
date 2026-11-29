"""Bounded, operation-local reuse of immutable checked note data."""
from collections import OrderedDict
from contextvars import ContextVar
from functools import wraps
from inspect import signature
from time import monotonic

_active = ContextVar('save_work', default=None)
_session_cache = ContextVar('session_validation_cache', default=None)
_archive_proofs = ContextVar('session_archive_proofs', default=None)
_deflate_cache = ContextVar('session_deflate_cache', default=None)


def archive_proofs():return _archive_proofs.get()
def deflate_cache():return _deflate_cache.get()


def _total(cache):
    # The exact same immutable bundle is shared by several derived checks.
    # Charging it once per function evicted useful indexes immediately.
    buffers={};structures={};extra=0
    for key,value in cache.items():
        buffers[id(key[1])]=len(key[1])
        if isinstance(value,bytes):buffers[id(value)]=len(value)
        if key[0].__name__=='read_structure' and isinstance(value,tuple) and len(value)==3:
            structures[id(value[2])]=len(value[2])*768
        if key[0].__name__=='_append_context':
            buffers[id(value.data)]=len(value.data)
            structures[id(value.events)]=len(value.events)*768
            extra+=len(value.ids)*120
    return sum(buffers.values())+sum(structures.values())+extra


def checkpoint():
    work = _active.get()
    if work is not None:
        work.poll()


class _Work:
    def __init__(self, progress, cancelled):
        self.progress, self.cancelled = progress, cancelled
        self.cache = OrderedDict()
        self.cache_bytes = 0
        self.started = monotonic()
        self.last_poll = 0
        self.last_progress = -1
        self.validation_hits=0

    def emit(self, value):
        if value > self.last_progress:
            self.last_progress = value
            self.progress(value)

    def poll(self):
        now = monotonic()
        if now - self.last_poll < .05:
            return
        self.last_poll = now
        if self.cancelled():
            from formats.ne_loader import LoadCancelled
            raise LoadCancelled()
        self.emit(min(29, 1 + int((now - self.started) * 2)))


def checked_once(function):
    @wraps(function)
    def checked(data, *args, **kwargs):
        work = _active.get()
        if work is None or type(data) is not bytes or args or kwargs:
            return function(data, *args, **kwargs)
        work.poll()
        key = (function, data)
        if key in work.cache:
            work.validation_hits+=1
            work.cache.move_to_end(key)
            return work.cache[key]
        result = function(data)
        work.cache[key] = result
        work.cache_bytes = _total(work.cache)
        while len(work.cache) > 16 or work.cache_bytes > 512 * 1024 * 1024:
            removed, value = work.cache.popitem(last=False)
            work.cache_bytes = _total(work.cache)
        return result
    return checked


def save_operation(function):
    params = signature(function)
    @wraps(function)
    def save(*args, **kwargs):
        bound = params.bind(*args, **kwargs)
        bound.apply_defaults()
        if _active.get() is not None:
            return function(*args, **kwargs)
        work = _Work(bound.arguments['progress'], bound.arguments['cancelled'])
        shared=_session_cache.get()
        if shared is not None:
            work.cache=shared
            work.cache_bytes=_total(shared)
        # Reserve the initial range for native page work. Archive copy and
        # validation retain their own measured byte/stage progress afterward.
        first = True
        def report(value):
            nonlocal first
            if first and value == 0:
                first = False
                work.poll()
                return
            first = False
            work.emit(30 + int(value * .7) if value < 100 else 100)
        bound.arguments['progress'] = report
        token = _active.set(work)
        try:
            work.poll()
            return function(*bound.args, **bound.kwargs)
        finally:
            from infrastructure.ne_diagnostics import emit
            stage('finished')
            emit('save_work_summary',level='INFO',elapsed_ms=round((monotonic()-work.started)*1000,2),
                 validation_cache_hits=work.validation_hits,retained_bytes=work.cache_bytes)
            if shared is None:work.cache.clear()
            _active.reset(token)
    return save


from contextlib import contextmanager


@contextmanager
def session_validation(cache, archive_cache=None, compressed_cache=None):
    """Reuse exact immutable bytes in a bounded, session-owned read index."""
    token=_session_cache.set(cache)
    proof_token=_archive_proofs.set(archive_cache)
    deflate_token=_deflate_cache.set(compressed_cache)
    try:yield
    finally:
        while len(cache)>16 or _total(cache)>512*1024*1024:
            cache.popitem(last=False)
        _session_cache.reset(token)
        _archive_proofs.reset(proof_token)
        _deflate_cache.reset(deflate_token)


def stage(name):
    work = _active.get()
    if work is None: return
    now = monotonic()
    from infrastructure.ne_diagnostics import emit
    previous = getattr(work, 'stage_name', None)
    if previous is not None:
        emit('save_stage', level='DEBUG', stage=previous,
             elapsed_ms=round((now-work.stage_started)*1000, 2))
    work.stage_name, work.stage_started = name, now
