"""Read-only release notes; no embedded network or filesystem resources."""
from html import escape
from html.parser import HTMLParser

from PyQt6.QtCore import QByteArray, QUrl
from PyQt6.QtGui import QDesktopServices, QTextCursor, QTextDocument
from PyQt6.QtWidgets import QTextBrowser


class _ReleaseHTML(HTMLParser):
    tags = frozenset(('p', 'br', 'hr', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
                      'ul', 'ol', 'li', 'b', 'strong', 'i', 'em', 'u', 's',
                      'code', 'pre', 'blockquote', 'table', 'tr', 'th', 'td'))
    hidden = frozenset(('script', 'style', 'iframe', 'object', 'head'))

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.suppressed = []

    def handle_starttag(self, tag, attrs):
        if self.suppressed or tag in self.hidden:
            self.suppressed.append(tag)
        elif tag in self.tags:
            self.parts.append('<' + tag + '>')
        elif tag == 'img':
            self.parts.append(escape(dict(attrs).get('alt', '') or ''))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.suppressed:
            if tag in self.suppressed:
                # Unclosed void elements inside scripts must not unhide content.
                index = len(self.suppressed) - 1 - self.suppressed[::-1].index(tag)
                del self.suppressed[index:]
        elif tag in self.tags and tag not in ('br', 'hr'):
            self.parts.append('</' + tag + '>')

    def handle_data(self, data):
        if not self.suppressed:
            self.parts.append(escape(data))


class ReleaseNotesView(QTextBrowser):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.setAccessibleName('版本更新说明')
        self.anchorClicked.connect(self.open_link)
        self.document().setDefaultStyleSheet(
            'h1 {font-size:22px;} h2 {font-size:18px;} '
            'p, li {line-height:145%;} pre {white-space:pre-wrap;}')

    def loadResource(self, resource_type, name):
        return QByteArray()

    def open_link(self, url):
        if url.scheme().lower() == 'https' and url.host() and not url.userInfo():
            QDesktopServices.openUrl(QUrl(url))

    def show_release(self, release):
        if release.notes_format == 'html':
            parser = _ReleaseHTML()
            parser.feed(release.notes)
            parser.close()
            self.setHtml(''.join(parser.parts))
        elif release.notes_format == 'text':
            self.setPlainText(release.notes)
        else:
            self.document().setMarkdown(
                release.notes, QTextDocument.MarkdownFeature.MarkdownDialectGitHub
                | QTextDocument.MarkdownFeature.MarkdownNoHTML)
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        self.setTextCursor(cursor)
        self.verticalScrollBar().setValue(0)
