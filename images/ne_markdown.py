"""Markdown bridge for the note editor, including lossless local Qt layout.

Native NTB text remains editable. Qt-only structure is retained in the existing
rich-text manifest and restored only when the native text still matches it.
"""
import html
import re
from PyQt6.QtCore import Qt
from PyQt6.QtGui import (QTextCursor, QTextCharFormat, QTextFormat, QTextBlockFormat,
                        QTextDocument, QTextTable, QTextLength, QTextListFormat, QFont, QColor, QBrush)
from images import ne_rich_text as rich

PROPERTIES = ('BlockQuoteLevel', 'BlockCodeLanguage', 'BlockCodeFence',
              'BlockNonBreakableLines', 'BlockTrailingHorizontalRulerWidth')


def utf16(text):
    return len(text.encode('utf-16-le')) // 2


def layout_properties(doc):
    result = []
    block = doc.begin()
    while block.isValid():
        fmt = block.blockFormat()
        values = {}
        for name in PROPERTIES:
            key = getattr(QTextFormat.Property, name)
            if fmt.hasProperty(key):
                value = fmt.property(key)
                if isinstance(value, (str, int, bool, float)):
                    values[name] = value
        result.append(values)
        block = block.next()
    return result


def snapshot(doc):
    return doc.toHtml(), layout_properties(doc)


def _restore_layout(doc, blocks):
    """Reapply layout that QTextDocument.toHtml() cannot round-trip.

    Qt falls back to the UI font and a 9.75pt body size when loading its own
    HTML. It also drops the private quote/code block properties. The saved
    rich runs and block kinds are authoritative, so restore those values after
    setHtml() instead of treating the two lossy formats as equal.
    """
    block = doc.begin()
    for saved in blocks:
        if not block.isValid() or not isinstance(saved, dict):
            return False
        runs = saved.get('runs')
        if not isinstance(runs, list) or ''.join(r.get('text', '') for r in runs) != block.text():
            return False
        fmt = block.blockFormat()
        fmt.setHeadingLevel(saved.get('heading', 0))
        fmt.setAlignment({'left': Qt.AlignmentFlag.AlignLeft,
                          'center': Qt.AlignmentFlag.AlignHCenter,
                          'right': Qt.AlignmentFlag.AlignRight}[saved.get('align', 'left')])
        kind = saved.get('list', 'none')
        if kind == 'blockquote':
            fmt.setProperty(QTextFormat.Property.BlockQuoteLevel, 1)
        else:
            fmt.clearProperty(QTextFormat.Property.BlockQuoteLevel)
        if kind == 'codeblock':
            fmt.setProperty(QTextFormat.Property.BlockCodeFence, '`')
            fmt.setProperty(QTextFormat.Property.BlockNonBreakableLines, True)
            fmt.setProperty(QTextFormat.Property.BlockCodeLanguage, saved.get('language') or 'plaintext')
        else:
            fmt.clearProperty(QTextFormat.Property.BlockCodeFence)
            fmt.clearProperty(QTextFormat.Property.BlockNonBreakableLines)
            fmt.clearProperty(QTextFormat.Property.BlockCodeLanguage)
        QTextCursor(block).setBlockFormat(fmt)
        offset = 0
        for run in runs:
            length = utf16(run.get('text', ''))
            cursor = QTextCursor(doc)
            cursor.setPosition(block.position() + offset)
            cursor.setPosition(block.position() + offset + length,
                               QTextCursor.MoveMode.KeepAnchor)
            # Replace, rather than merge, so HTML body fallback and table-header
            # backgrounds cannot survive into the saved Markdown model.
            cursor.setCharFormat(QTextCharFormat())
            cursor.mergeCharFormat(rich.char_format(
                dict(run, code=True) if kind == 'codeblock' else run))
            offset += length
        if offset != utf16(block.text()):
            return False
        block = block.next()
    return not block.isValid()


def _legacy_equivalent(saved, current):
    """Accept only the known v18-beta differences in older manifests.

    Early v18 stores used different heading point sizes and represented
    quote/code text as ordinary paragraphs or preformatted runs. Qt's current
    extractor exposes those as BlockQuote/CodeBlock and normalizes heading
    sizes. Everything else, including visible character styles, must match.
    """
    if len(saved) != len(current):
        return False
    for before, after in zip(saved, current):
        if (''.join(run['text'] for run in before['runs'])
                != ''.join(run['text'] for run in after['runs'])):
            return False
        if before['heading'] != after['heading'] or before['align'] != after['align']:
            return False
        legacy_task = before['list'] == 'bullet' and after['list'] == 'check'
        legacy_code = (before['list'] == 'none' and after['list'] == 'codeblock'
                       and all(run['family'].lower() in ('monospace', 'consolas', 'courier new')
                               for run in before['runs'] if run['text']))
        if before['list'] != after['list'] and not (legacy_task or legacy_code):
            return False
        if before['list'] in ('bullet', 'number', 'check') and after['list'] in ('bullet', 'number', 'check') and not legacy_task:
            if before.get('indent', 1) != after.get('indent', 1):
                return False
        if before['list'] == 'check' and after['list'] == 'check' and before.get('checked') != after.get('checked'):
            return False
        if len(before['runs']) != len(after['runs']):
            return False
        for left, right in zip(before['runs'], after['runs']):
            if left['text'] != right['text']:
                return False
            for key in ('bold', 'italic', 'underline', 'strike', 'color', 'highlight', 'family', 'sup', 'sub', 'link'):
                if left.get(key) != right.get(key):
                    return False
            monospace = left['family'].lower() in ('monospace', 'consolas', 'courier new')
            code_run = bool(left.get('code')) or bool(right.get('code')) or monospace
            if not before['heading'] and not code_run and abs(float(left['size']) - float(right['size'])) > .01:
                return False
    return True


def restore_document(style):
    meta = style.get('markdown', {})
    if not meta.get('html') or meta.get('rich_hash') != rich.blocks_hash(style.get('rich', [])):
        return None
    doc = rich.SafeDocument()
    default = QFont('Arial')
    default.setPointSizeF(style['size'] * 72 / 96)
    doc.setDefaultFont(default)
    doc.setHtml(meta['html'])
    if not _restore_layout(doc, style.get('rich', [])):
        return None
    # Qt applies a table header cell's visual fill as a character background
    # when HTML is restored. It is cell decoration, not a Markdown highlight.
    seen_tables=set(); block=doc.begin()
    while block.isValid():
        table=QTextCursor(block).currentTable()
        if table and table.firstPosition() not in seen_tables:
            seen_tables.add(table.firstPosition())
            for column in range(table.columns()):
                cell=table.cellAt(0,column); inner=cell.firstCursorPosition().block()
                while inner.isValid() and inner.position()<=cell.lastCursorPosition().position():
                    cursor=QTextCursor(inner);cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
                    clear=QTextCharFormat();clear.setBackground(QBrush(Qt.BrushStyle.NoBrush));cursor.mergeCharFormat(clear)
                    inner=inner.next()
        block=block.next()
    saved = style.get('rich', [])
    current = rich.extract(doc, style)
    if current != saved and not _legacy_equivalent(saved, current):
        return None
    doc.setDocumentMargin(0)
    return doc


def parse(source, style):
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
    doc.setMarkdown(source, QTextDocument.MarkdownFeature.MarkdownDialectGitHub)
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
        fmt = table.format()
        fmt.setCellPadding(6); fmt.setCellSpacing(0); fmt.setBorder(1)
        fmt.setBorderBrush(QColor('#d5dce5')); fmt.setBorderCollapse(True)
        fmt.setWidth(QTextLength(QTextLength.Type.PercentageLength, 100))
        fmt.setTopMargin(8); fmt.setBottomMargin(8); table.setFormat(fmt)
        for row in range(table.rows()):
            for column in range(table.columns()):
                cell = table.cellAt(row, column)
                first = cell.firstCursorPosition().block()
                following = first.next()
                if not first.text() and following.isValid() and following.position() <= cell.lastCursorPosition().position():
                    cursor = QTextCursor(first); cursor.setPosition(following.position(), QTextCursor.MoveMode.KeepAnchor); cursor.removeSelectedText()
                if row == 0:
                    cell_format = cell.format(); cell_format.setBackground(QColor('#f1f5f9')); cell.setFormat(cell_format)
                block = cell.firstCursorPosition().block()
                while block.isValid() and block.position() <= cell.lastCursorPosition().position():
                    cursor = QTextCursor(block); paragraph = block.blockFormat()
                    paragraph.setTopMargin(0); paragraph.setBottomMargin(0)
                    paragraph.setLeftMargin(0); paragraph.setRightMargin(0)
                    cursor.setBlockFormat(paragraph); block = block.next()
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
        if fmt.foreground().style() != Qt.BrushStyle.NoBrush and fmt.foreground().color().name() != style['color'] and not link:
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

def _render_inline_text(text,style):
    return ''.join(run['text'] for run in rich.inline_runs(text,style))

def _match(items,pos,target,style):
    texts=[];p=pos
    while p<len(items) and len(texts)<3:
        kind,value=items[p]
        if kind=='blank' or (kind=='text' and not value.strip()):p+=1;continue
        if kind!='text':break
        texts.append(value);p+=1
        candidate=' '.join(texts)
        if _render_inline_text(candidate,style)==target:return True,p,candidate
    q=pos
    while q<len(items) and items[q][0]!='text':q+=1
    return False,min(len(items),q+1),None

def _split_row(line):
    body=line.strip()
    if body.startswith('|'):body=body[1:]
    if body.endswith('|'):body=body[:-1]
    cells=[];current=[];escaped=False
    for ch in body:
        if escaped:current.append('\\'+ch);escaped=False;continue
        if ch=='\\':escaped=True;continue
        if ch=='|':cells.append(''.join(current).strip());current=[]
        else:current.append(ch)
    cells.append(''.join(current).strip())
    return cells

def _set_block_text(block,text,style):
    cursor=QTextCursor(block)
    cursor.setPosition(block.position())
    cursor.setPosition(block.position()+block.length()-1,QTextCursor.MoveMode.KeepAnchor)
    run=rich.base_run(style,text)
    cursor.insertText(text,rich.char_format(run))

def _base_style(block,style):
    result=dict(style);iterator=block.begin()
    if iterator.atEnd():return result
    fragment=iterator.fragment()
    if not fragment.isValid():return result
    fmt=fragment.charFormat()
    if fmt.fontPointSize()>0:result['size']=fmt.fontPointSize()*96/72
    families=fmt.fontFamilies()
    if families:result['family']=families[0]
    result['bold']=fmt.fontWeight()>=QFont.Weight.Bold
    result['italic']=fmt.fontItalic();result['underline']=fmt.fontUnderline()
    if fmt.foreground().style()!=Qt.BrushStyle.NoBrush:result['color']=fmt.foreground().color().name()
    return result

def editor_parse(source,style):
    """Build the normal-mode document: real Markdown characters, Qt block layout."""
    if len(source)>60000:raise ValueError('Markdown 内容最多 60,000 字符')
    doc=parse(source,style)
    doc.setProperty(rich.SOURCE_FLAG,True)
    bases=[];probe=doc.begin()
    while probe.isValid():bases.append(_base_style(probe,style));probe=probe.next()
    items=source_items(source);pos=0;index=0;block=doc.begin()
    while block.isValid():
        cursor=QTextCursor(block);table=cursor.currentTable()
        if table is not None and table.firstPosition()==block.position():
            rows=[];p=pos
            while p<len(items) and items[p][0]=='blank':p+=1
            while p<len(items) and items[p][0]=='table':
                cells=_split_row(items[p][1])
                if not all(re.fullmatch(r':?-{1,}:?',cell) for cell in cells):rows.append(cells)
                p+=1
            for r_idx,cells in enumerate(rows[:table.rows()]):
                for c_idx,cell in enumerate(cells[:table.columns()]):
                    cell_block=table.cellAt(r_idx,c_idx).firstCursorPosition().block()
                    offset=index+r_idx*table.columns()+c_idx
                    base=bases[offset] if offset<len(bases) else style
                    _set_block_text(cell_block,cell,base)
                    cell_block.setUserState(rich.RAW_STATE|(rich.BOLD_STATE if base.get('bold') else 0))
            pos=p
        elif cursor.currentTable() is not None:
            pass
        elif block.blockFormat().nonBreakableLines() or block.blockFormat().hasProperty(QTextFormat.Property.BlockCodeFence):
            while pos<len(items) and items[pos][0]!='code':pos+=1
            if pos<len(items):pos+=1
        elif block.blockFormat().hasProperty(QTextFormat.Property.BlockTrailingHorizontalRulerWidth):
            while pos<len(items) and items[pos][0] not in ('hr','blank'):pos+=1
            if pos<len(items):pos+=1
        else:
            text=block.text()
            if text:
                matched,newpos,candidate=_match(items,pos,text,style)
                if matched:
                    base=bases[index] if index<len(bases) else style
                    heading=block.blockFormat().headingLevel()
                    _set_block_text(block,candidate,base)
                    block.setUserState(rich.RAW_STATE|(rich.BOLD_STATE if base.get('bold') else 0))
                    pos=newpos
        block=block.next();index+=1
    return doc

def editor_document(style):
    """Editor document; falls back to the legacy rich document if Markdown cannot match."""
    meta=style.get('markdown') or {}
    source=meta.get('source')
    if source is not None:
        try:
            doc=editor_parse(source,style)
            if rich.extract(doc,style)==style.get('rich'):return doc
        except (ValueError,TypeError):
            pass
    try:
        rendered=restore_document(style) or rich.document(style)
        doc=editor_parse(serialize(rendered,style),style)
        if rich.extract(doc,style)==style.get('rich'):return doc
    except (ValueError,TypeError):
        pass
    return restore_document(style) or rich.document(style)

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

def metadata(doc, style, source=None):
    blocks = rich.extract(doc, style)
    text = source if source is not None else serialize(doc, style)
    try:
        rendered = parse(text, style) if rich.source_document(doc) else doc
    except (ValueError, TypeError):
        rendered = doc
    markup, properties = snapshot(rendered)
    return dict(source=text, rich_hash=rich.blocks_hash(blocks), html=markup, blocks=properties)
