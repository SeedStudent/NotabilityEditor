"""Queue Finder document-open events until startup and document workers finish."""
from collections import deque
from pathlib import Path

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QTimer
from PyQt6.QtWidgets import QApplication


class NativeApplication(QApplication):
    def __init__(self, arguments):
        # Cocoa may deliver a FileOpen event during QApplication construction.
        self._pending_documents = deque()
        self._document_window = None
        self._document_timer = None
        super().__init__(arguments)
        self._document_timer = QTimer(self)
        self._document_timer.setSingleShot(True)
        self._document_timer.timeout.connect(self._open_next_document)
        for argument in arguments[1:]:
            if not argument.startswith('-'):
                self.queue_document(argument)

    def event(self, event):
        if event.type() == QEvent.Type.FileOpen:
            path = event.file()
            if not path and event.url().isLocalFile():
                path = event.url().toLocalFile()
            if path:
                self.queue_document(path)
                event.accept()
                return True
        return super().event(event)

    def queue_document(self, path):
        path = str(Path(path).expanduser().absolute())
        if path not in self._pending_documents:
            self._pending_documents.append(path)
        if self._document_window is not None and self._document_timer is not None:
            self._document_timer.start(0)

    def finish_document_startup(self, window):
        self._document_window = window
        if self._pending_documents:
            self._document_timer.start(0)

    def _open_next_document(self):
        window = self._document_window
        if window is None or sip.isdeleted(window) or not self._pending_documents:
            return
        workspace = getattr(window, 'workspace', None)
        busy = any(getattr(window, name, None) is not None
                   for name in ('worker', 'saver', 'pdf_importer'))
        if (busy or (workspace is not None and workspace.busy())
                or self.activeModalWidget() is not None):
            self._document_timer.start(100)
            return
        path = self._pending_documents.popleft()
        window.showNormal() if window.isMinimized() else window.show()
        window.raise_()
        window.activateWindow()
        window.handle_incoming_file(path)
        if self._pending_documents:
            self._document_timer.start(100)

    def stop_document_events(self):
        self._document_timer.stop()
        self._pending_documents.clear()
        self._document_window = None
