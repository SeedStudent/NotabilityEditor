"""Markdown <-> sticky-note rich blocks and character tags.

Qt's document is the parsing intermediate, not a widget or a canvas. This module
owns syntax, escaping and style conversion; it never imports the renderer or UI.
Callers need a Qt GUI application before constructing documents.
"""
import html
import re
from PyQt6.QtCore import Qt
from PyQt6.QtGui import (QTextCursor, QTextCharFormat, QTextFormat, QTextBlockFormat,
                        QTextDocument, QTextDocumentFragment, QTextLength, QTextListFormat,
                        QFont, QColor, QBrush)
from images import ne_rich_text as rich


def utf16(text):
    return len(text.encode('utf-16-le')) // 2


def parse_document(source, style):
    if len(source) > 60000:
        raise ValueError('Markdown 内容最多 60,000 字符')
    # Images are not part of the note text model. Refuse instead of silently
    # erasing object replacement characters during native-text extraction.
    if re.search(r'!\[[^\n]*?\]\s*\(|<\s*(?:img|iframe|object)\b', source, re.I):
        raise ValueError('便签文字暂不支持内嵌图片；请使用画布的图片工具插入图片')
    doc = rich.SafeDocument()
    font = QFont('Arial')
    font.setPointSizeF(style['size'] * 72 / 96)
    doc.setDefaultFont(font)
    # Qt 6.5 folds adjacent HTML paragraphs in Markdown into one inline block,
    # even with blank lines. Parse standalone HTML paragraphs through its HTML
    # reader, then insert those fragments at isolated Markdown placeholders.
    lines=[]; fence=None; paragraphs={}; prefix='NEHTMLPARAGRAPH'
    while prefix in source:prefix+='X'
    for line in source.splitlines(keepends=True):
        marker=re.match(r'^ {0,3}(`{3,}|~{3,})',line)
        if marker:
            value=marker.group(1)
            if fence is None:fence=value
            elif value[0]==fence[0] and len(value)>=len(fence):fence=None
            lines.append(line);continue
        if fence is None and re.fullmatch(r' {0,3}<p\b[^\n]*</p>[ \t]*(?:\r?\n)?',line,re.I):
            token=prefix+str(len(paragraphs));paragraphs[token]=line
            line='\n\n'+token+'\n\n'
        lines.append(line)
    doc.setMarkdown(''.join(lines), QTextDocument.MarkdownFeature.MarkdownDialectGitHub)
    for token,markup in paragraphs.items():
        fragment=rich._scratch(style);fragment.setHtml(markup.strip())
        cursor=doc.find(token)
        if cursor.isNull():raise ValueError('HTML 段落解析失败')
        first=cursor.selectionStart()
        cursor.insertFragment(QTextDocumentFragment(fragment))
        QTextCursor(doc.findBlock(first)).setBlockFormat(fragment.begin().blockFormat())
    if '\ufffc' in doc.toPlainText():
        raise ValueError('便签文字暂不支持嵌入对象')
    # Qt 6.5 inserts an empty paragraph before the first table header when a
    # table follows a quote. Remove only that leading, empty cell paragraph.
    tables = {}
    block = doc.begin()
    while block.isValid():
        table = QTextCursor(block).currentTable()
        if table:tables[table.firstPosition()] = table
        block = block.next()
    for table in tables.values():
        for row in range(table.rows()):
            for column in range(table.columns()):
                cell = table.cellAt(row, column)
                first = cell.firstCursorPosition().block()
                following = first.next()
                if not first.text() and following.isValid() and following.position() <= cell.lastCursorPosition().position():
                    cursor = QTextCursor(first); cursor.setPosition(following.position(), QTextCursor.MoveMode.KeepAnchor); cursor.removeSelectedText()
    # Apply ==highlight== after parsing, across style fragments, but never
    # inside code. Reverse positions keep UTF-16 cursor offsets stable.
    block = doc.begin()
    while block.isValid():
        fmt = block.blockFormat()
        if not fmt.hasProperty(QTextFormat.Property.BlockCodeFence) and not fmt.nonBreakableLines():
            for match in reversed(list(re.finditer(r'(?<![\\=])==([^=\n]+)==', block.text()))):
                cursor = QTextCursor(doc)
                start = block.position() + utf16(block.text()[:match.start()])
                end = start + utf16(match.group())
                probe = QTextCursor(doc); probe.setPosition(start + 2)
                if probe.charFormat().fontFixedPitch():
                    continue
                cursor.setPosition(end - 2); cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor); cursor.removeSelectedText()
                cursor.setPosition(start); cursor.setPosition(start + 2, QTextCursor.MoveMode.KeepAnchor); cursor.removeSelectedText()
                cursor.setPosition(start); cursor.setPosition(end - 4, QTextCursor.MoveMode.KeepAnchor)
                char = QTextCharFormat(); char.setBackground(QColor('#fff176')); cursor.mergeCharFormat(char)
        block = block.next()
    # Normalize heading sizes so editor, native NTB and restored rendering agree.
    block = doc.begin()
    while block.isValid():
        level = block.blockFormat().headingLevel()
        if level:
            cursor = QTextCursor(block); cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
            fmt = QTextCharFormat(); fmt.setFontPointSize(rich.HEADINGS[level] * 72 / 96); fmt.setFontWeight(QFont.Weight.Bold)
            cursor.mergeCharFormat(fmt)
        block = block.next()
    doc.setDocumentMargin(0)
    rich.extract(doc, style)
    return doc


def escape(text):
    text = html.escape(text, quote=False)
    return re.sub(r'([\\`*_{}\[\]()#+.!|>~=-])', r'\\\1', text)


def inline(block, style, as_html=False):
    chunks = []
    it = block.begin()
    heading = block.blockFormat().headingLevel()
    while not it.atEnd():
        fragment = it.fragment(); it += 1
        if not fragment.isValid():
            continue
        text, fmt = fragment.text().replace('\u2028', ' ').replace('\ufffc', ''), fragment.charFormat()
        if not text:
            continue
        css = []
        size = fmt.fontPointSize() * 96 / 72
        default_size = rich.HEADINGS.get(heading, style['size'])
        families = fmt.fontFamilies() or []
        code = fmt.fontFixedPitch() or bool(families and families[0].lower() in ('monospace', 'consolas', 'courier new'))
        link = fmt.anchorHref() if fmt.isAnchor() else ''
        if size and abs(size - default_size) > .05 and not code:
            css.append(f'font-size:{fmt.fontPointSize():g}pt')
        if fmt.foreground().style() != Qt.BrushStyle.NoBrush and fmt.foreground().color().name() != style['color']:
            css.append('color:' + fmt.foreground().color().name())
        highlight = fmt.background().style() != Qt.BrushStyle.NoBrush
        highlight_mark = highlight and fmt.background().color().name().lower() == '#fff176'
        if highlight and not highlight_mark:
            css.append('background-color:' + fmt.background().color().name())
        if families and not code and families[0] not in ('Arial', 'Sans Serif'):
            css.append('font-family:' + families[0].replace(';', '').replace('"', ''))
        # Inline HTML is valid Markdown and keeps formatting that CommonMark
        # cannot express. Use it for mixed styles, whitespace and underline.
        special = (as_html or bool(css) or fmt.fontUnderline() or bool(link)
                   or fmt.verticalAlignment() != QTextCharFormat.VerticalAlignment.AlignNormal)
        value = html.escape(text, quote=False).replace('|', '&#124;') if special else escape(text)
        if code:
            value = '<code>' + html.escape(text, quote=False).replace('|', '&#124;') + '</code>'
        if fmt.fontWeight() >= QFont.Weight.Bold and not heading:
            value = '<strong>' + value + '</strong>' if special else '**' + value + '**'
        if fmt.fontItalic():
            value = '<em>' + value + '</em>' if special else '*' + value + '*'
        if fmt.fontStrikeOut():
            value = '<s>' + value + '</s>' if special else '~~' + value + '~~'
        if highlight_mark:
            value = '==' + value + '=='
        if fmt.fontUnderline() and not link:
            value = '<u>' + value + '</u>'
        if fmt.verticalAlignment() == QTextCharFormat.VerticalAlignment.AlignSuperScript:
            value = '<sup>' + value + '</sup>'
        elif fmt.verticalAlignment() == QTextCharFormat.VerticalAlignment.AlignSubScript:
            value = '<sub>' + value + '</sub>'
        if css:
            value = '<span style="' + html.escape(';'.join(css), quote=True) + '">' + value + '</span>'
        if link:
            value = '<a href="' + html.escape(link, quote=True) + '">' + value + '</a>'
        chunks.append(value)
    return ''.join(chunks)


def serialize(doc, style):
    if rich.source_document(doc):return _serialize_source(doc,style)
    output = []
    block = doc.begin()
    seen_tables = set()
    while block.isValid():
        cursor = QTextCursor(block)
        table = cursor.currentTable()
        if table:
            position = table.firstPosition()
            if position not in seen_tables:
                seen_tables.add(position)
                rows = []
                for row in range(table.rows()):
                    cells = []
                    for col in range(table.columns()):
                        cell = table.cellAt(row, col)
                        b = cell.firstCursorPosition().block(); parts = []
                        while b.isValid() and b.position() <= cell.lastCursorPosition().position():
                            parts.append(inline(b, style, True)); b = b.next()
                        cells.append('<br>'.join(parts))
                    rows.append('| ' + ' | '.join(cells) + ' |')
                    if row == 0:
                        rows.append('| ' + ' | '.join(['---'] * table.columns()) + ' |')
                output.append('\n'.join(rows))
            block = block.next(); continue
        fmt = block.blockFormat()
        if fmt.hasProperty(QTextFormat.Property.BlockCodeFence) or fmt.nonBreakableLines():
            language = fmt.stringProperty(QTextFormat.Property.BlockCodeLanguage) or 'plaintext'
            lines = []
            while block.isValid() and (block.blockFormat().hasProperty(QTextFormat.Property.BlockCodeFence) or block.blockFormat().nonBreakableLines()):
                current = block.blockFormat().stringProperty(QTextFormat.Property.BlockCodeLanguage) or 'plaintext'
                if current != language:
                    break
                lines.append(block.text()); block = block.next()
            text = '\n'.join(lines)
            longest = max([len(m.group()) for m in re.finditer(r'`+', text)] or [0])
            fence = '`' * max(3, longest + 1)
            output.append(fence + ('' if language == 'plaintext' else language) + '\n' + text + '\n' + fence)
            continue
        if fmt.hasProperty(QTextFormat.Property.BlockTrailingHorizontalRulerWidth):
            output.append('---'); block = block.next(); continue
        listing = block.textList()
        if listing:
            from PyQt6.QtGui import QTextListFormat
            number = listing.format().style() == QTextListFormat.Style.ListDecimal
            group = []; counters = {}
            while block.isValid():
                current = block.textList()
                if not current or (current.format().style() == QTextListFormat.Style.ListDecimal) != number:
                    break
                current_fmt = block.blockFormat()
                indent_level = current.format().indent()
                if number:
                    counters[indent_level] = counters.get(indent_level, 0) + 1
                    marker = str(counters[indent_level]) + '. '
                else:
                    marker = '- '
                if current_fmt.marker() == QTextBlockFormat.MarkerType.Checked:
                    marker = '- [x] '
                elif current_fmt.marker() == QTextBlockFormat.MarkerType.Unchecked:
                    marker = '- [ ] '
                indent = '  ' * max(0, indent_level - 1)
                group.append(indent + marker + inline(block, style))
                block = block.next()
            output.append('\n'.join(group))
            continue
        level = fmt.intProperty(QTextFormat.Property.BlockQuoteLevel)
        if level:
            group = []
            while block.isValid() and block.blockFormat().intProperty(QTextFormat.Property.BlockQuoteLevel) > 0:
                depth = block.blockFormat().intProperty(QTextFormat.Property.BlockQuoteLevel)
                value = inline(block, style)
                group.append(('> ' * depth + value) if value else ('> ' * depth).rstrip())
                block = block.next()
            output.append('\n>\n'.join(group))
            continue
        value = inline(block, style)
        if fmt.headingLevel():
            value = '#' * fmt.headingLevel() + ' ' + value
        if fmt.alignment() & (Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignRight):
            alignment = 'center' if fmt.alignment() & Qt.AlignmentFlag.AlignHCenter else 'right'
            value = '<p align="' + alignment + '">' + inline(block, style, True) + '</p>'
        if value:
            output.append(value)
        block = block.next()
    return '\n\n'.join(output)


def source_items(source):
    """Split Markdown source into ordered inline fragments for block matching."""
    items=[];lines=source.replace('\r\n','\n').replace('\r','\n').split('\n');i=0
    while i<len(lines):
        line=lines[i]
        m=re.match(r'^\s{0,3}(`{3,}|~{3,})\s*(.*)$',line)
        if m:
            fence=m.group(1);i+=1
            while i<len(lines):
                stripped=lines[i].strip()
                if stripped and set(stripped)<=set(fence[0]) and len(stripped)>=len(fence):
                    i+=1;break
                items.append(('code',lines[i]));i+=1
            continue
        if not line.strip():items.append(('blank',''));i+=1;continue
        if re.match(r'^\s{0,3}(?:-{3,}|\*{3,}|_{3,})\s*$',line):
            items.append(('hr',''));i+=1;continue
        if re.match(r'^\s*\|.*\|\s*$',line):items.append(('table',line));i+=1;continue
        m=re.match(r'^\s{0,3}(#{1,6})\s+(.*)$',line)
        if m:items.append(('text',m.group(2)));i+=1;continue
        m=re.match(r'^\s{0,3}((?:>\s?)+)(.*)$',line)
        if m:items.append(('text',m.group(2)));i+=1;continue
        m=re.match(r'^(\s*)([-*+]|\d+[.)])\s+(.*)$',line)
        if m:
            items.append(('text',re.sub(r'^\[[ xX]\]\s+','',m.group(3))));i+=1;continue
        items.append(('text',line.strip()));i+=1
    return items


def _serialize_source(doc,style):
    output=[];block=doc.begin();seen_tables=set()
    while block.isValid():
        cursor=QTextCursor(block);table=cursor.currentTable()
        if table:
            position=table.firstPosition()
            if position not in seen_tables:
                seen_tables.add(position);rows=[]
                for row in range(table.rows()):
                    cells=[]
                    for column in range(table.columns()):
                        cell=table.cellAt(row,column)
                        inner=cell.firstCursorPosition().block();parts=[]
                        while inner.isValid() and inner.position()<=cell.lastCursorPosition().position():
                            parts.append(inner.text());inner=inner.next()
                        cells.append('<br>'.join(parts))
                    rows.append('| '+' | '.join(cells)+' |')
                    if row==0:rows.append('| '+' | '.join(['---']*table.columns())+' |')
                output.append('\n'.join(rows))
            block=block.next();continue
        fmt=block.blockFormat()
        if fmt.hasProperty(QTextFormat.Property.BlockCodeFence) or fmt.nonBreakableLines():
            language=fmt.stringProperty(QTextFormat.Property.BlockCodeLanguage) or 'plaintext'
            lines=[]
            while block.isValid() and (block.blockFormat().hasProperty(QTextFormat.Property.BlockCodeFence) or block.blockFormat().nonBreakableLines()):
                current=block.blockFormat().stringProperty(QTextFormat.Property.BlockCodeLanguage) or 'plaintext'
                if current!=language:break
                lines.append(block.text());block=block.next()
            text='\n'.join(lines)
            longest=max([len(m.group()) for m in re.finditer(r'`+',text)] or [0])
            fence='`'*max(3,longest+1)
            output.append(fence+('' if language=='plaintext' else language)+'\n'+text+'\n'+fence)
            continue
        if fmt.hasProperty(QTextFormat.Property.BlockTrailingHorizontalRulerWidth):
            output.append('---');block=block.next();continue
        listing=block.textList()
        if listing:
            number=listing.format().style()==QTextListFormat.Style.ListDecimal
            group=[];counters={}
            while block.isValid():
                current=block.textList()
                if not current or (current.format().style()==QTextListFormat.Style.ListDecimal)!=number:break
                current_fmt=block.blockFormat();level=current.format().indent()
                if number:
                    counters[level]=counters.get(level,0)+1
                    marker=str(counters[level])+'. '
                else:marker='- '
                if current_fmt.marker()==QTextBlockFormat.MarkerType.Checked:marker='- [x] '
                elif current_fmt.marker()==QTextBlockFormat.MarkerType.Unchecked:marker='- [ ] '
                group.append('  '*max(0,level-1)+marker+block.text())
                block=block.next()
            output.append('\n'.join(group));continue
        level=fmt.intProperty(QTextFormat.Property.BlockQuoteLevel)
        if level:
            group=[]
            while block.isValid() and block.blockFormat().intProperty(QTextFormat.Property.BlockQuoteLevel)>0:
                depth=block.blockFormat().intProperty(QTextFormat.Property.BlockQuoteLevel)
                value=block.text()
                group.append(('> '*depth+value) if value else ('> '*depth).rstrip())
                block=block.next()
            output.append('\n>\n'.join(group));continue
        value=block.text()
        if fmt.headingLevel():value='#'*fmt.headingLevel()+' '+value
        if fmt.alignment()&(Qt.AlignmentFlag.AlignHCenter|Qt.AlignmentFlag.AlignRight):
            alignment='center' if fmt.alignment()&Qt.AlignmentFlag.AlignHCenter else 'right'
            value='<p align="'+alignment+'">'+value+'</p>'
        if value:output.append(value)
        block=block.next()
    return '\n\n'.join(output)


def to_blocks(source, style):
    """Decode Markdown into the validated rich blocks used by native NTB tags."""
    return rich.extract(parse_document(source, style), style)


def from_blocks(blocks, style):
    """Encode rich blocks as Markdown, without loading saved display metadata."""
    rich.validate(blocks)
    return serialize(rich.document_from_blocks(dict(style, rich=blocks)), style)

