"""Native Qt Markdown input shortcuts, block shortcuts and focus-driven syntax reveal."""
import re
from PyQt6.QtCore import Qt
from PyQt6.QtGui import (QTextCursor, QTextCharFormat, QTextBlockFormat, QTextListFormat,
                        QTextFormat, QTextDocumentFragment, QFont, QColor, QSyntaxHighlighter)
from PyQt6.QtWidgets import QTextEdit, QPlainTextEdit, QApplication
from images import ne_markdown_codec as codec, ne_markdown_render as md, ne_rich_text as rich


class CompositionMixin:
    preedit = ''

    def inputMethodEvent(self, event):
        self.preedit = event.preeditString()
        super().inputMethodEvent(event)
        if not self.preedit and event.commitString() and hasattr(self, 'format_markdown'):
            self.format_markdown()

    def commit_composition(self):
        if self.preedit:
            QApplication.inputMethod().commit()
        return not self.preedit


class SourceEdit(CompositionMixin, QPlainTextEdit):
    def keyPressEvent(self, event):
        if self.preedit and event.key() == Qt.Key.Key_Escape:
            QApplication.inputMethod().reset(); event.accept(); return
        super().keyPressEvent(event)


class MarkdownViewHighlighter(QSyntaxHighlighter):
    """Render inline Markdown; marker characters are hidden unless their block has focus."""

    def __init__(self, document, style):
        super().__init__(document)
        self.note_style = style
        self.expanded = set()

    def set_expanded(self, numbers):
        numbers = {number for number in numbers if number >= 0}
        changed = self.expanded ^ numbers
        self.expanded = numbers
        for number in changed:
            block = self.document().findBlockByNumber(number)
            if block.isValid():
                self.rehighlightBlock(block)

    def highlightBlock(self, text):
        block = self.currentBlock()
        state = block.userState()
        if state <= 0 or not (state & rich.RAW_STATE):
            return
        block_format = block.blockFormat()
        if (block_format.hasProperty(QTextFormat.Property.BlockCodeFence)
                or block_format.nonBreakableLines()):
            return
        heading = min(6, max(0, block_format.headingLevel()))
        base = dict(self.note_style, bold=bool(state & rich.BOLD_STATE))
        expanded = block.blockNumber() in self.expanded
        for start, length, run, marker in rich.inline_spans(text, base, heading):
            if marker:
                char = QTextCharFormat()
                if expanded:
                    char.setForeground(QColor(rich.MARKER_COLOR))
                else:
                    char.setFontPointSize(rich.MARKER_MIN_SIZE)
                    char.setForeground(QColor(0, 0, 0, 0))
            else:
                char = rich.char_format(run)
            self.setFormat(codec.utf16(text[:start]), codec.utf16(text[start:start+length]), char)


class MarkdownTextEdit(CompositionMixin, QTextEdit):
    def __init__(self, style, parent=None):
        super().__init__(parent)
        self.note_style = style
        self.setAcceptRichText(False)
        self.highlighter = None
        self.cursorPositionChanged.connect(self.update_expanded)
        self.selectionChanged.connect(self.update_expanded)

    def attach_highlighter(self):
        if self.highlighter is not None and self.highlighter.document() is not self.document():
            self.highlighter = None
        if self.highlighter is None and rich.source_document(self.document()):
            self.highlighter = MarkdownViewHighlighter(self.document(), self.note_style)
        if self.highlighter is not None:
            self.update_expanded()

    def reset_highlighter(self):
        self.highlighter = None
        self.attach_highlighter()

    def ensure_raw(self):
        self._ensure_raw_state()
        self.update_expanded()

    def update_expanded(self):
        if self.highlighter is None:
            return
        cursor = self.textCursor()
        blocks = set()
        if cursor.hasSelection():
            first = self.document().findBlock(cursor.selectionStart()).blockNumber()
            last = self.document().findBlock(cursor.selectionEnd()).blockNumber()
            blocks.update(range(min(first, last), max(first, last) + 1))
        else:
            blocks.add(cursor.blockNumber())
        self.highlighter.set_expanded(blocks)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update_expanded()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if self.highlighter is not None:
            self.highlighter.set_expanded(set())

    def _ensure_raw_state(self):
        if rich.source_document(self.document()):
            block = self.textCursor().block()
            if block.isValid() and block.userState() <= 0:
                block.setUserState(rich.RAW_STATE)
                # Paste can finish before the raw state is assigned. Repaint
                # this block now rather than waiting for another keystroke.
                if self.highlighter is not None:
                    self.highlighter.rehighlightBlock(block)

    def keyPressEvent(self, event):
        if self.preedit:
            if event.key() == Qt.Key.Key_Escape:
                QApplication.inputMethod().reset(); event.accept(); return
            super().keyPressEvent(event); return
        cursor = self.textCursor()
        fmt = cursor.blockFormat()
        enter = event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        plain = not event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier)
        if enter and plain and not cursor.hasSelection():
            text = cursor.block().text()
            code = fmt.nonBreakableLines()
            fence = re.fullmatch(r'```([\w+-]*)', text)
            if fence:
                cursor.beginEditBlock(); cursor.select(QTextCursor.SelectionType.BlockUnderCursor); cursor.removeSelectedText()
                block = QTextBlockFormat(); char = rich.char_format(rich.base_run(self.note_style))
                if not code:
                    block.setNonBreakableLines(True); block.setProperty(QTextFormat.Property.BlockCodeFence, '```')
                    block.setProperty(QTextFormat.Property.BlockCodeLanguage, fence.group(1)); char.setFontFamilies(['Consolas']); char.setFontFixedPitch(True)
                cursor.setBlockFormat(block); cursor.setCharFormat(char); cursor.endEditBlock(); self.setTextCursor(cursor); return
            if text.strip() in ('---', '***', '___') and not code:
                cursor.beginEditBlock(); cursor.select(QTextCursor.SelectionType.BlockUnderCursor); cursor.insertHtml('<hr><p></p>'); cursor.endEditBlock(); self.setTextCursor(cursor)
                self._ensure_raw_state(); return
            if not text and (cursor.currentList() or fmt.intProperty(QTextFormat.Property.BlockQuoteLevel)):
                if cursor.currentList():cursor.currentList().remove(cursor.block())
                cursor.setBlockFormat(QTextBlockFormat()); self.setTextCursor(cursor); return
        super().keyPressEvent(event)
        if plain:
            if enter and fmt.headingLevel():
                cursor = self.textCursor(); cursor.setBlockFormat(QTextBlockFormat()); cursor.setCharFormat(rich.char_format(rich.base_run(self.note_style))); self.setTextCursor(cursor)
            else:
                self.format_markdown()
        self._ensure_raw_state()

    def insertFromMimeData(self, mime):
        text = mime.text()
        if len(text) > 60000:
            return
        markdown = re.search(r'(?m)^(?:#{1,6} |[-*] |\d+\. |> |```|\|)|[*_`~]|==|\[[^\]\n]+\]\(|</?(?:p|span|a|u|sup|sub|strong|em|code)\b', text)
        if '\n' in text and markdown:
            try:
                source_backed = rich.source_document(self.document())
                doc = md.editor_parse(text, self.note_style) if source_backed else md.parse(text, self.note_style)
                states = []; block = doc.begin()
                while block.isValid():
                    states.append(block.userState()); block = block.next()
                cursor = self.textCursor(); start = cursor.selectionStart()
                cursor.insertFragment(QTextDocumentFragment(doc))
                if source_backed:
                    block = self.document().findBlock(start)
                    for state in states:
                        if not block.isValid(): break
                        if state > 0: block.setUserState(state)
                        block = block.next()
                    if self.highlighter is not None:
                        self.highlighter.rehighlight()
                self.setTextCursor(cursor)
                return
            except ValueError:
                pass  # Preserve unsupported syntax as editable literal text.
        super().insertFromMimeData(mime)
        self.format_markdown()
        self._ensure_raw_state()

    def format_markdown(self):
        """Block-level shortcuts only; inline Markdown stays as literal text."""
        if self.preedit:return
        cursor = self.textCursor(); block = cursor.block(); text = block.text()
        if cursor.hasSelection() or cursor.position() != block.position() + codec.utf16(text):return
        if block.blockFormat().nonBreakableLines():return
        heading = re.fullmatch(r'(#{1,6}) ', text)
        task = re.fullmatch(r'\[([ xX])\] ', text) if cursor.currentList() else None
        prefix = text in ('- ', '* ', '+ ', '1. ', '> ')
        if not (heading or task or prefix):return
        cursor.beginEditBlock(); cursor.select(QTextCursor.SelectionType.BlockUnderCursor); cursor.removeSelectedText()
        bf = cursor.blockFormat()
        if heading:
            level = len(heading.group(1)); bf.setHeadingLevel(level); cursor.setBlockFormat(bf)
            char = QTextCharFormat(); char.setFontWeight(QFont.Weight.Bold); char.setFontPointSize(rich.HEADINGS[level] * 72 / 96); cursor.mergeCharFormat(char)
        elif task:
            bf.setMarker(QTextBlockFormat.MarkerType.Unchecked if task.group(1) == ' ' else QTextBlockFormat.MarkerType.Checked); cursor.setBlockFormat(bf)
        elif text == '> ':
            bf.setProperty(QTextFormat.Property.BlockQuoteLevel, 1); bf.setLeftMargin(24); cursor.setBlockFormat(bf)
        else:
            lf = QTextListFormat(); lf.setIndent(1); lf.setStyle(QTextListFormat.Style.ListDecimal if text == '1. ' else QTextListFormat.Style.ListDisc); cursor.createList(lf)
        cursor.endEditBlock(); self.setTextCursor(cursor)


class MarkdownHighlighter(QSyntaxHighlighter):
    """Source-mode syntax colours."""

    def highlightBlock(self, text):
        rules = [(r'^#{1,6}\s.*', '#1d4ed8', True), (r'\*\*.+?\*\*|==.+?==', '#a16207', True),
                 (r'`[^`]*`|^```.*', '#7c3aed', False), (r'!?\[[^]]*\]\([^)]*\)', '#047857', False),
                 (r'^\s*(?:[-*+] |\d+\. |> )', '#2563eb', True), (r'</?[^>]+>', '#64748b', False)]
        for pattern, color, bold in rules:
            for match in re.finditer(pattern, text):
                fmt = QTextCharFormat(); fmt.setForeground(QColor(color))
                if bold:fmt.setFontWeight(QFont.Weight.Bold)
                self.setFormat(codec.utf16(text[:match.start()]), codec.utf16(match.group()), fmt)
