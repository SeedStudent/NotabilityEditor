"""Markdown screen layout, source-backed editor documents and restoration.

Syntax/tag conversion is delegated to ne_markdown_codec. This module owns the
visual table treatment and the Qt HTML/layout snapshot used by the canvas.
"""
import re
from PyQt6.QtCore import Qt
from PyQt6.QtGui import (QTextCursor, QTextCharFormat, QTextFormat, QTextBlockFormat,
                        QTextDocument, QTextDocumentFragment, QTextLength, QTextListFormat,
                        QFont, QColor, QBrush)
from images import ne_rich_text as rich
from images.ne_markdown_codec import utf16, serialize, source_items
from images import ne_markdown_codec as codec

PROPERTIES = ('BlockQuoteLevel', 'BlockCodeLanguage', 'BlockCodeFence',
              'BlockNonBreakableLines', 'BlockTrailingHorizontalRulerWidth')


def parse(source, style):
    """Render converted Markdown with the application's table appearance."""
    doc = codec.parse_document(source, style)
    tables = {}
    block = doc.begin()
    while block.isValid():
        table = QTextCursor(block).currentTable()
        if table:
            tables[table.firstPosition()] = table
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
                if row == 0:
                    cell_format = cell.format(); cell_format.setBackground(QColor('#f1f5f9')); cell.setFormat(cell_format)
                block = cell.firstCursorPosition().block()
                while block.isValid() and block.position() <= cell.lastCursorPosition().position():
                    cursor = QTextCursor(block); paragraph = block.blockFormat()
                    paragraph.setTopMargin(0); paragraph.setBottomMargin(0)
                    paragraph.setLeftMargin(0); paragraph.setRightMargin(0)
                    cursor.setBlockFormat(paragraph); block = block.next()
    return doc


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
    # A leading inline span describes that span, not the paragraph's base.
    # Inheriting **bold** here makes every following plain span bold as well.
    result=dict(style)
    table=QTextCursor(block).currentTable()
    if table and table.cellAt(block.position()).row()<table.format().headerRowCount():result['bold']=True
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
        # Legacy/new notes have no rich field. Compare with their rendered
        # content, so a new blank editor still enables Markdown input.
        expected=style.get('rich')
        if expected is None:expected=rich.extract(rendered,style)
        if rich.extract(doc,style)==expected:return doc
    except (ValueError,TypeError):
        pass
    return restore_document(style) or rich.document(style)


def metadata(doc, style, source=None):
    blocks = rich.extract(doc, style)
    text = source if source is not None else serialize(doc, style)
    try:
        rendered = parse(text, style) if rich.source_document(doc) else doc
    except (ValueError, TypeError):
        rendered = doc
    markup, properties = snapshot(rendered)
    return dict(source=text, rich_hash=rich.blocks_hash(blocks), html=markup, blocks=properties)
