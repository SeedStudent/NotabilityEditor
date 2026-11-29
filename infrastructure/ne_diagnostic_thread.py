"""Explicit QThread entry attachment and operation propagation."""
import functools
import time
from PyQt6.QtCore import QThread, Qt
from infrastructure import ne_diagnostics as diagnostics


class DiagnosticQThread(QThread):
    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        run = cls.__dict__.get('run')
        if run is None:
            return
        @functools.wraps(run)
        def traced(self, *args, **kwargs):
            previous = diagnostics.attach_thread()
            token = diagnostics._operation.set(self._diagnostic_task)
            started = time.perf_counter_ns()
            diagnostics.emit('operation_start', critical=True, name=type(self).__name__,
                task_id=self._diagnostic_task, parent_operation_id=self._diagnostic_operation)
            try:
                return run(self, *args, **kwargs)
            except BaseException as exc:
                self._diagnostic_result = 'failed'
                diagnostics.exception('worker', exc)
                raise
            finally:
                cancelled = getattr(getattr(self,'stop',None),'is_set',lambda:False)()
                outcome = self._diagnostic_result or ('cancelled' if cancelled else
                    'succeeded' if getattr(self,'succeeded',False) is True else 'unknown')
                diagnostics.emit('worker_outcome', critical=True, outcome=outcome,
                    task_id=self._diagnostic_task, parent_operation_id=self._diagnostic_operation)
                diagnostics.emit('operation_end', critical=True, outcome=outcome,
                    name=type(self).__name__, task_id=self._diagnostic_task,
                    parent_operation_id=self._diagnostic_operation,
                    elapsed_ms=(time.perf_counter_ns()-started)/1e6)
                diagnostics._operation.reset(token)
                diagnostics.detach_thread(previous)
        cls.run = traced

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if hasattr(self, 'failed'):
            self.failed.connect(self._diagnostic_failed, Qt.ConnectionType.DirectConnection)
        if hasattr(self, 'cancelled'):
            self.cancelled.connect(self._diagnostic_cancelled, Qt.ConnectionType.DirectConnection)

    def _diagnostic_failed(self, *ignored):
        self._diagnostic_failed_seen = True
        self._diagnostic_result = 'failed'

    def _diagnostic_cancelled(self, *ignored):
        if self._diagnostic_result != 'failed':
            self._diagnostic_result = 'cancelled'

    def start(self, *args, **kwargs):
        self._diagnostic_failed_seen = False
        self._diagnostic_result = None
        self._diagnostic_task = next(diagnostics._ids)
        self._diagnostic_operation = diagnostics._operation.get()
        return super().start(*args, **kwargs)
