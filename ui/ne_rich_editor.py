"""Cancellable native editor with synchronized Markdown source and rich layout."""
import copy, hashlib, re, html
from pathlib import Path
from PyQt6.QtCore import Qt
from PyQt6.QtGui import (QTextCursor,QTextCharFormat,QTextBlockFormat,QTextListFormat,QTextTableFormat,QTextFormat,QTextDocumentFragment,QFont,QColor,QBrush)
from PyQt6.QtWidgets import (QApplication,QDialog,QVBoxLayout,QMenuBar,QTabWidget,QDialogButtonBox,QMessageBox,QFileDialog,QColorDialog,QLabel,QInputDialog)
from images import ne_rich_text as rich, ne_sticky as notes, ne_markdown_render as md, ne_markdown_codec as codec
from ui.ne_markdown_edit import MarkdownTextEdit,SourceEdit,MarkdownHighlighter
from ui.ne_rich_shortcut_data import default_editor_bindings
from ui.ne_rich_shortcuts import RichEditorShortcutManager, show_editor_shortcuts

DEFAULT_EDITOR_SHORTCUTS=default_editor_bindings()
MODE_SHORTCUT=DEFAULT_EDITOR_SHORTCUTS['source_mode']

class RichEditor(QDialog):
    def __init__(self,canvas):
        super().__init__(canvas.window()); self.canvas=canvas; self.item=notes.selected(canvas); self.style=copy.deepcopy(self.item['sticky'])
        self.setWindowTitle('编辑便签文字 · Markdown'); self.resize(860,650); self.setMinimumSize(560,420)
        layout=QVBoxLayout(self); layout.setContentsMargins(16,8,16,12)
        self.menu=QMenuBar(self); self.menu.setNativeMenuBar(False); layout.setMenuBar(self.menu)
        self.editor=MarkdownTextEdit(self.style); self.editor.setAccessibleName('便签普通模式编辑器'); self.editor.setCursorWidth(2)
        self.doc=md.editor_document(self.style); self.doc.setParent(self.editor); self.editor.setDocument(self.doc); self.editor.attach_highlighter()
        self.source=SourceEdit(); self.source.setAccessibleName('Markdown 源代码编辑器'); self.source.setFont(QFont('Consolas',12))
        self.highlighter=MarkdownHighlighter(self.source.document())
        self.tabs=QTabWidget(); self.tabs.addTab(self.editor,'普通模式'); self.tabs.addTab(self.source,'源代码模式'); layout.addWidget(self.tabs)
        self.hint=QLabel('输入 Markdown 即时排版；'+MODE_SHORTCUT+' 切换模式。有损格式会阻止应用，请先导出 Markdown 保留原稿。'); self.hint.setWordWrap(True); layout.addWidget(self.hint)
        self._switching=False; self._mode=0; self.shortcut_actions={}
        source_backed=rich.source_document(self.doc)
        self._source_snapshot=self.style.get('markdown',{}).get('source') if source_backed else None
        self._rendered_snapshot=md.snapshot(self.doc) if source_backed else None
        if self._source_snapshot is not None:self.source.setPlainText(self._source_snapshot)
        self._normal_cursor=(0,0); self._normal_scroll=0
        self.install_menus(); self.tabs.currentChanged.connect(self.switch_mode)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Apply|QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        buttons.button(QDialogButtonBox.StandardButton.Apply).setText('应用'); buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self.apply)
        buttons.rejected.connect(self.reject); layout.addWidget(buttons)
        self.editor.setStyleSheet('QTextEdit{padding:18px;border:1px solid #d9e0e8;border-radius:6px;background:#fff;color:#202124;}')
        self.source.setStyleSheet('QPlainTextEdit{padding:16px;border:1px solid #d9e0e8;border-radius:6px;background:#f8fafc;color:#334155;}')
        self.editor.setFocus()

    def active(self): return self.source if self._mode else self.editor
    def raw_mode(self): return rich.source_document(self.editor.document())
    def format_document(self):
        """Map the visible selection before applying a Qt character format.

        Wrapping selected text inside existing Markdown markers can produce
        ****text****, or leave an outer tag after clearing the selection.
        Character formatting acts on the rendered document instead.
        """
        if not self.raw_mode():return True
        old=self.editor.document(); selection=self.editor.textCursor()
        blocks=rich.extract(old,self.style)
        style=dict(self.style,rich=blocks,text=rich.plain(blocks))
        style['markdown']=md.metadata(old,self.style,self.current_source())
        document=md.restore_document(style)
        if document is None:
            self.hint.setText('当前选区无法映射到排版内容，请切换到源代码模式调整。');return False
        def position(value):
            block=old.findBlock(value);target=document.findBlockByNumber(block.blockNumber())
            if not target.isValid():raise ValueError('选区段落不匹配')
            offset=value-block.position();text=block.text()
            if block.userState()>0 and block.userState()&rich.RAW_STATE:
                # QTextCursor positions are UTF-16; tokenizer positions are Python indices.
                limit=len(text.encode('utf-16-le')[:offset*2].decode('utf-16-le','ignore'))
                visible=''.join(text[start:min(start+length,limit)] for start,length,_,marker in rich.scan_inline(text) if not marker and start<limit)
                offset=codec.utf16(html.unescape(visible))
            return target.position()+min(offset,target.length()-1)
        try:anchor,point=position(selection.anchor()),position(selection.position())
        except ValueError as exc:self.hint.setText(str(exc));return False
        document.setParent(self.editor);self.editor.setDocument(document);self.doc=document
        self.editor.reset_highlighter();cursor=QTextCursor(document);cursor.setPosition(anchor);cursor.setPosition(point,QTextCursor.MoveMode.KeepAnchor);self.editor.setTextCursor(cursor)
        self._source_snapshot=None;self._rendered_snapshot=None
        return True
    def write_raw(self,left,right=None,placeholder=''):
        right=left if right is None else right
        c=self.editor.textCursor(); text=c.selectedText().replace('\u2029','\n')
        c.beginEditBlock(); start=c.selectionStart()
        if text:
            c.insertText(left+text+right); c.setPosition(start+codec.utf16(left)); c.setPosition(start+codec.utf16(left+text),QTextCursor.MoveMode.KeepAnchor)
        elif placeholder:
            c.insertText(left+placeholder+right); c.setPosition(start+codec.utf16(left)); c.setPosition(start+codec.utf16(left+placeholder),QTextCursor.MoveMode.KeepAnchor)
        else:
            c.insertText(left+right); c.setPosition(start+codec.utf16(left))
        c.endEditBlock(); self.editor.setTextCursor(c); self.editor.setFocus(); self.editor.ensure_raw()
    def install_menus(self):
        def add(menu,label,callback,key=None,action_id=None):
            a=menu.addAction(label); a.triggered.connect(lambda checked=False:callback())
            if action_id:
                self.shortcut_actions[action_id]=a
            if key:
                a.setShortcut(key); a.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            return a
        edit=self.menu.addMenu('编辑(&E)')
        for label,name,action_id in [('撤销','undo','undo'),('重做','redo','redo'),('剪切','cut','cut'),('复制','copy','copy'),('粘贴','paste','paste'),('全选','selectAll','select_all')]:
            add(edit,label,lambda n=name:getattr(self.active(),n)(),DEFAULT_EDITOR_SHORTCUTS[action_id],action_id)
        edit.addSeparator(); add(edit,'自定义便签编辑器快捷键…',self.configure_shortcuts)
        para=self.menu.addMenu('段落(&P)')
        for level,name,action_id in zip(range(7),('段落','一级标题','二级标题','三级标题','四级标题','五级标题','六级标题'),('paragraph','heading_1','heading_2','heading_3','heading_4','heading_5','heading_6')):
            add(para,name,lambda n=level:self.heading(n),DEFAULT_EDITOR_SHORTCUTS[action_id],action_id)
        para.addSeparator(); add(para,'提升标题级别',lambda:self.change_heading(-1),DEFAULT_EDITOR_SHORTCUTS['heading_up'],'heading_up'); add(para,'降低标题级别',lambda:self.change_heading(1),DEFAULT_EDITOR_SHORTCUTS['heading_down'],'heading_down')
        # Table and rule creation are hidden until the native bridge preserves them.
        # Code, quotes and ordered lists are supported; preflight checks lossy details.
        add(para,'代码块',lambda:self.block_style('code'),DEFAULT_EDITOR_SHORTCUTS['code_block'],'code_block'); add(para,'引用',lambda:self.block_style('quote'),DEFAULT_EDITOR_SHORTCUTS['quote'],'quote'); para.addSeparator()
        add(para,'有序列表',lambda:self.listing(QTextListFormat.Style.ListDecimal),DEFAULT_EDITOR_SHORTCUTS['ordered_list'],'ordered_list')
        add(para,'无序列表',lambda:self.listing(QTextListFormat.Style.ListDisc),DEFAULT_EDITOR_SHORTCUTS['unordered_list'],'unordered_list')
        add(para,'任务列表',self.task,DEFAULT_EDITOR_SHORTCUTS['task_list'],'task_list'); add(para,'切换任务完成状态',lambda:self.task(True)); add(para,'取消列表',lambda:self.listing(None),DEFAULT_EDITOR_SHORTCUTS['clear_list'],'clear_list')
        add(para,'增加列表缩进',lambda:self.indent(1),DEFAULT_EDITOR_SHORTCUTS['indent'],'indent'); add(para,'减少列表缩进',lambda:self.indent(-1),DEFAULT_EDITOR_SHORTCUTS['outdent'],'outdent'); para.addSeparator()
        add(para,'在上方插入段落',lambda:self.insert_paragraph(True)); add(para,'在下方插入段落',lambda:self.insert_paragraph(False))
        align=para.addMenu('对齐')
        for name,value in [('左对齐',Qt.AlignmentFlag.AlignLeft),('居中',Qt.AlignmentFlag.AlignHCenter),('右对齐',Qt.AlignmentFlag.AlignRight)]:add(align,name,lambda v=value:self.align(v))
        fmt=self.menu.addMenu('格式(&O)')
        for key,name,action_id,shortcut in [('bold','加粗','bold','Ctrl+B'),('italic','斜体','italic','Ctrl+I'),('underline','下划线','underline','Ctrl+U'),('code','行内代码','inline_code','Ctrl+E'),('strike','删除线','strike','Alt+S'),('highlight','高亮','highlight','Ctrl+H'),('sup','上标','superscript','Alt+R'),('sub','下标','subscript','Alt+T')]:add(fmt,name,lambda k=key:self.toggle(k),DEFAULT_EDITOR_SHORTCUTS[action_id],action_id)
        fmt.addSeparator(); add(fmt,'超链接…',self.link,DEFAULT_EDITOR_SHORTCUTS['link'],'link'); add(fmt,'移除超链接',self.unlink)
        fmt.addSeparator(); add(fmt,'文字颜色…',lambda:self.color(False)); add(fmt,'高亮颜色…',lambda:self.color(True))
        size=fmt.addMenu('字号')
        for n in (12,14,16,18,24,30,36,48,72):add(size,str(n),lambda v=n:self.size(v))
        add(fmt,'清除选中样式',self.clear_format,DEFAULT_EDITOR_SHORTCUTS['clear_format'],'clear_format')
        view=self.menu.addMenu('视图(&V)'); self.source_action=add(view,'源代码模式',lambda:self.tabs.setCurrentIndex(0 if self._mode else 1),MODE_SHORTCUT,'source_mode'); self.source_action.setCheckable(True)
        files=self.menu.addMenu('Markdown'); add(files,'导入 Markdown…',self.import_file); add(files,'导出 Markdown…',self.export_file)
        self.editor_shortcut_manager=RichEditorShortcutManager(self)
        self.editor_shortcut_manager.apply()

    def configure_shortcuts(self):
        show_editor_shortcuts(self,self.editor_shortcut_manager)

    def wrap(self,left,right=None,placeholder='文字'):
        right=left if right is None else right; c=self.source.textCursor(); text=c.selectedText().replace('\u2029','\n') or placeholder
        c.beginEditBlock(); start=c.selectionStart(); c.insertText(left+text+right); c.setPosition(start+codec.utf16(left)); c.setPosition(start+codec.utf16(left+text),QTextCursor.MoveMode.KeepAnchor); c.endEditBlock(); self.source.setTextCursor(c); self.source.setFocus()
    def source_lines(self,transform):
        c=self.source.textCursor(); start,end=c.selectionStart(),c.selectionEnd(); c.setPosition(start); c.movePosition(QTextCursor.MoveOperation.StartOfBlock)
        c.setPosition(end,QTextCursor.MoveMode.KeepAnchor); c.movePosition(QTextCursor.MoveOperation.EndOfBlock,QTextCursor.MoveMode.KeepAnchor)
        c.insertText('\n'.join(transform(line) for line in c.selectedText().replace('\u2029','\n').split('\n'))); self.source.setTextCursor(c); self.source.setFocus()
    def each_block(self,callback):
        c=self.editor.textCursor(); start,end=c.selectionStart(),c.selectionEnd(); b=self.editor.document().findBlock(start); c.beginEditBlock()
        while b.isValid() and (b.position()<end or b.position()<=start):callback(QTextCursor(b)); b=b.next()
        c.endEditBlock(); self.editor.setFocus()
    def merge(self,fmt):self.editor.mergeCurrentCharFormat(fmt); self.editor.setFocus()
    def toggle(self,key):
        marks={'bold':('**','**'),'italic':('*','*'),'underline':('<u>','</u>'),'strike':('~~','~~'),'highlight':('==','=='),'code':('`','`'),'sup':('<sup>','</sup>'),'sub':('<sub>','</sub>')}
        if self._mode:self.wrap(*marks[key]); return
        if not self.format_document():return
        old=self.editor.currentCharFormat(); f=QTextCharFormat()
        if key=='bold':f.setFontWeight(QFont.Weight.Normal if old.fontWeight()>=QFont.Weight.Bold else QFont.Weight.Bold)
        elif key=='italic':f.setFontItalic(not old.fontItalic())
        elif key=='underline':f.setFontUnderline(not old.fontUnderline())
        elif key=='strike':f.setFontStrikeOut(not old.fontStrikeOut())
        elif key=='highlight':
            if old.background().style()!=Qt.BrushStyle.NoBrush:f.setBackground(QBrush(Qt.BrushStyle.NoBrush))
            else:f.setBackground(QColor('#fff176'))
        elif key=='code':f.setFontFamilies(['Arial' if old.fontFixedPitch() else 'Consolas']); f.setFontFixedPitch(not old.fontFixedPitch())
        else:
            value=QTextCharFormat.VerticalAlignment.AlignSuperScript if key=='sup' else QTextCharFormat.VerticalAlignment.AlignSubScript
            f.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignNormal if old.verticalAlignment()==value else value)
        self.merge(f)
    def size(self,n):
        if self._mode:self.wrap(f'<span style="font-size:{n*72/96:g}pt">','</span>'); return
        if not self.format_document():return
        f=QTextCharFormat(); f.setFontPointSize(n*72/96); self.merge(f)
    def heading(self,n):
        if self._mode:self.source_lines(lambda line:('#'*n+' ' if n else '')+re.sub(r'^#{1,6}\s+','',line)); return
        def apply(c):
            if c.currentList():c.currentList().remove(c.block())
            bf=QTextBlockFormat(); bf.setHeadingLevel(n); c.setBlockFormat(bf); c.select(QTextCursor.SelectionType.BlockUnderCursor)
            f=QTextCharFormat(); f.setFontPointSize(rich.HEADINGS.get(n,self.style['size'])*72/96); f.setFontWeight(QFont.Weight.Bold if n else QFont.Weight.Normal); c.mergeCharFormat(f)
        self.each_block(apply)
    def change_heading(self,delta):
        if self._mode:
            m=re.match(r'^(#{1,6}) ',self.source.textCursor().block().text()); level=len(m.group(1)) if m else 0
        else:level=self.editor.textCursor().blockFormat().headingLevel()
        self.heading(max(1,min(6,level+delta)))
    def listing(self,kind):
        if self._mode:
            prefix='' if kind is None else '1. ' if kind==QTextListFormat.Style.ListDecimal else '- '
            self.source_lines(lambda line:prefix+re.sub(r'^\s*(?:[-*+] |\d+\. )(?:\[[ xX]\] )?','',line)); return
        if kind is None:
            def remove(c):
                if c.currentList():c.currentList().remove(c.block())
                f=c.blockFormat(); f.setIndent(0); f.setMarker(QTextBlockFormat.MarkerType.NoMarker); c.setBlockFormat(f)
            self.each_block(remove)
        else:
            f=QTextListFormat(); f.setIndent(1); f.setStyle(kind); self.editor.textCursor().createList(f)
        self.editor.setFocus()
    def task(self,toggle=False):
        if self._mode:
            def change(line):
                checked=bool(re.match(r'^\s*[-*+] \[[xX]\] ',line)); prefix='- [x] ' if toggle and not checked else '- [ ] '
                return prefix+re.sub(r'^\s*[-*+] (?:\[[ xX]\] )?','',line)
            self.source_lines(change); return
        if not self.editor.textCursor().currentList():self.listing(QTextListFormat.Style.ListDisc)
        def mark(c):
            f=c.blockFormat(); f.setMarker(QTextBlockFormat.MarkerType.Unchecked if not toggle or f.marker()==QTextBlockFormat.MarkerType.Checked else QTextBlockFormat.MarkerType.Checked); c.setBlockFormat(f)
        self.each_block(mark)
    def indent(self,delta):
        if self._mode:self.source_lines(lambda line:'  '+line if delta>0 else re.sub(r'^ {1,2}','',line)); return
        listing=self.editor.textCursor().currentList()
        if listing:f=listing.format(); f.setIndent(max(1,min(7,f.indent()+delta))); listing.setFormat(f)
    def block_style(self,kind):
        if self._mode:
            if kind=='code':self.wrap('```\n','\n```','代码')
            else:self.source_lines(lambda line:'> '+line)
            return
        def apply(c):
            f=c.blockFormat()
            if kind=='quote':
                enabled=not f.intProperty(QTextFormat.Property.BlockQuoteLevel); f.setProperty(QTextFormat.Property.BlockQuoteLevel,int(enabled)); f.setLeftMargin(24 if enabled else 0); c.setBlockFormat(f)
            else:
                enabled=not f.nonBreakableLines(); f.setNonBreakableLines(enabled)
                if enabled:f.setProperty(QTextFormat.Property.BlockCodeFence,'```')
                else:f.clearProperty(QTextFormat.Property.BlockCodeFence)
                c.setBlockFormat(f); c.select(QTextCursor.SelectionType.BlockUnderCursor); char=QTextCharFormat(); char.setFontFamilies(['Consolas' if enabled else 'Arial']); char.setFontFixedPitch(enabled); c.mergeCharFormat(char)
        self.each_block(apply)
    def insert_table(self):
        rows,ok=QInputDialog.getInt(self,'插入表格','行数（含表头）',3,2,30)
        if not ok:return
        cols,ok=QInputDialog.getInt(self,'插入表格','列数',2,1,12)
        if not ok:return
        if self._mode:
            text='| '+' | '.join(['标题']*cols)+' |\n| '+' | '.join(['---']*cols)+' |\n'; text+=('| '+' | '.join(['内容']*cols)+' |\n')*(rows-1); self.source.insertPlainText(text); return
        f=QTextTableFormat(); f.setBorder(1); f.setCellPadding(6); f.setCellSpacing(0); f.setHeaderRowCount(1); self.editor.textCursor().insertTable(rows,cols,f); self.editor.setFocus()
    def table_change(self,op):
        if self._mode:self.hint.setText('源码模式直接编辑表格行列，或切回普通模式使用表格菜单。'); return
        c=self.editor.textCursor(); table=c.currentTable()
        if not table:self.hint.setText('请先把光标放入表格。'); return
        cell=table.cellAt(c)
        if op=='row' and table.rows()<30:table.insertRows(cell.row()+1,1)
        elif op=='column' and table.columns()<12:table.insertColumns(cell.column()+1,1)
        elif op=='delete_row':table.removeRows(cell.row(),1)
        elif op=='delete_column':table.removeColumns(cell.column(),1)
        self.editor.setFocus()
    def insert_paragraph(self,above):
        c=self.active().textCursor(); c.movePosition(QTextCursor.MoveOperation.StartOfBlock if above else QTextCursor.MoveOperation.EndOfBlock)
        if self._mode:c.insertText('\n')
        elif self.raw_mode():c.insertBlock(QTextBlockFormat(),rich.char_format(rich.base_run(self.style))); c.block().setUserState(rich.RAW_STATE)
        else:c.insertBlock(QTextBlockFormat(),rich.char_format(rich.base_run(self.style)))
        if above:c.movePosition(QTextCursor.MoveOperation.PreviousBlock)
        self.active().setTextCursor(c); self.active().setFocus()
    def rule(self):
        if self._mode:self.source.insertPlainText('\n\n---\n\n')
        else:self.editor.textCursor().insertHtml('<hr><p></p>')
    def align(self,value):
        if self._mode:
            name='center' if value==Qt.AlignmentFlag.AlignHCenter else 'right' if value==Qt.AlignmentFlag.AlignRight else 'left'; self.wrap('<p align="'+name+'">','</p>'); return
        self.editor.setAlignment(value); self.editor.setFocus()
    def link(self):
        url,ok=QInputDialog.getText(self,'超链接','链接地址',text='https://')
        if not ok or not url.strip():return
        if self._mode:self.wrap('<a href="'+html.escape(url.strip(),quote=True)+'">','</a>','链接文字'); return
        if not self.format_document():return
        c=self.editor.textCursor(); f=QTextCharFormat(); f.setAnchor(True); f.setAnchorHref(url.strip()); f.setFontUnderline(True)
        if c.hasSelection():c.mergeCharFormat(f)
        else:f.setForeground(QColor('#2563eb'));c.insertText(url.strip(),f)
        self.editor.setFocus()
    def unlink(self):
        if self._mode:self.hint.setText('删除源码中的链接地址与 <a> 标签即可保留文字。'); return
        if not self.format_document():return
        f=QTextCharFormat(); f.setAnchor(False); f.setAnchorHref(''); self.merge(f)
    def clear_format(self):
        if self._mode:
            c=self.source.textCursor()
            if c.hasSelection():
                try:c.insertText(md.parse(c.selectedText().replace('\u2029','\n'),self.style).toPlainText())
                except ValueError as exc:self.hint.setText(str(exc))
            return
        if not self.format_document():return
        self.editor.textCursor().setCharFormat(rich.char_format(rich.base_run(self.style))); self.editor.setFocus()
    def color(self,highlight):
        color=QColorDialog.getColor(QColor('#fff176' if highlight else self.style['color']),self,'高亮颜色' if highlight else '文字颜色')
        if not color.isValid():return
        if self._mode:self.wrap('<span style="'+('background-color:' if highlight else 'color:')+color.name()+'">','</span>'); return
        if not self.format_document():return
        f=QTextCharFormat(); f.setBackground(color) if highlight else f.setForeground(color); self.merge(f)
    def replace_source(self,text):
        if self.source.toPlainText()==text:return
        c=self.source.textCursor(); c.select(QTextCursor.SelectionType.Document); c.insertText(text)
    def _render_source(self):
        source=self.source.toPlainText()
        if source==self._source_snapshot:return True
        try:
            doc=md.editor_parse(source,self.style); doc.setParent(self.editor); self.editor.setDocument(doc); self.doc=doc; self.editor.reset_highlighter()
            self._source_snapshot=source; self._rendered_snapshot=md.snapshot(self.doc)
            pos,anchor=self._normal_cursor; c=self.editor.textCursor(); c.setPosition(min(anchor,self.doc.characterCount()-1)); c.setPosition(min(pos,self.doc.characterCount()-1),QTextCursor.MoveMode.KeepAnchor); self.editor.setTextCursor(c); self.editor.verticalScrollBar().setValue(self._normal_scroll); return True
        except ValueError as exc:self.hint.setText(str(exc)); return False
    def switch_mode(self,index):
        if self._switching:return
        self._switching=True
        try:
            if not self.active().commit_composition():self.tabs.setCurrentIndex(self._mode); self.hint.setText('请先确认输入法候选文字。'); return
            if index==1:
                current=md.snapshot(self.editor.document()); c=self.editor.textCursor(); self._normal_cursor=(c.position(),c.anchor()); self._normal_scroll=self.editor.verticalScrollBar().value()
                if self._rendered_snapshot!=current:
                    source=rich.source_for(self.style,self.editor.document()) if self._rendered_snapshot is None else codec.serialize(self.editor.document(),self.style)
                    self.replace_source(source); self._source_snapshot=source; self._rendered_snapshot=current
                self._mode=1; self.source.setFocus(); self.hint.setText('编辑 Markdown 源代码；切回普通模式或点击应用时渲染。')
            elif not self._render_source():self.tabs.setCurrentIndex(1)
            else:self._mode=0; self.editor.setFocus(); self.hint.setText('输入 Markdown 即时排版；'+MODE_SHORTCUT+' 切换模式。')
            self.source_action.setChecked(bool(self._mode))
        finally:self._switching=False
    def convert(self):self.tabs.setCurrentIndex(0)
    def current_source(self):
        if self._source_snapshot is not None and self._rendered_snapshot==md.snapshot(self.editor.document()):return self._source_snapshot
        return rich.source_for(self.style,self.editor.document()) if self._rendered_snapshot is None else codec.serialize(self.editor.document(),self.style)
    def import_file(self):
        path,_=QFileDialog.getOpenFileName(self,'导入 Markdown','','Markdown (*.md *.markdown);;文本 (*.txt)')
        if not path:return
        try:
            p=Path(path)
            if p.stat().st_size>512000:raise ValueError('Markdown 文件过大')
            text=p.read_text('utf-8-sig')
            if len(text)>60000:raise ValueError('Markdown 内容最多 60,000 字符')
            self.tabs.setCurrentIndex(1)
            if self._mode==1:self.replace_source(text)
        except (OSError,UnicodeError,ValueError) as exc:QMessageBox.warning(self,'无法导入',str(exc))
    def export_file(self):
        if not self.active().commit_composition():return
        path,_=QFileDialog.getSaveFileName(self,'导出 Markdown','便签.md','Markdown (*.md)')
        if path:
            try:Path(path).write_text(self.source.toPlainText() if self._mode else self.current_source(),encoding='utf-8')
            except OSError as exc:QMessageBox.warning(self,'无法导出',str(exc))
    def reject(self):
        if self.active().preedit:QApplication.inputMethod().reset(); return
        super().reject()
    def apply(self):
        if not self.active().commit_composition():self.hint.setText('请先确认输入法候选文字。'); return
        if self._mode and not self._render_source():return
        try:
            blocks=rich.extract(self.editor.document(),self.style); style=dict(self.style,rich=blocks,text=rich.plain(blocks))
            style['markdown']=md.metadata(self.editor.document(),self.style,self.current_source()); notes.validate(style)
            from images.ne_markdown_compat import require_compatible
            require_compatible(style)
            height=self.item['height']; maximum=self.canvas.editPageSize(self.canvas.selected_image[0])[1]-self.item['y']
            while True:
                try:blob=notes.render(style,self.item['width'],height); break
                except ValueError:
                    if height>=maximum:raise ValueError('文字超过本页可用高度，请减少内容或扩大便签宽度')
                    height=min(maximum,height+24)
            before=self.canvas.imageState(); digest=hashlib.sha256(blob).hexdigest(); self.canvas.image_layers.assets[digest]=blob; self.item.update(sticky=style,asset=digest,height=height)
            if before!=self.canvas.imageState():self.canvas.edits.record_external(before,self.canvas.imageState(),self.canvas.restoreImageState)
            self.canvas.clearCache(); self.canvas.editsChanged.emit(); self.canvas.update(); self.accept()
        except ValueError as exc:self.hint.setText(str(exc))

def edit(canvas):
    from ui.ne_sticky_inline import commit_pending
    if not commit_pending(canvas):return
    item=notes.selected(canvas)
    if not item or item['locked']:return
    dialog=RichEditor(canvas); dialog.exec(); dialog.deleteLater()
