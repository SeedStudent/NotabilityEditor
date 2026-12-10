"""Plain text editing over the selected note; failed commits retain the draft."""
from PyQt6 import sip
from PyQt6.QtCore import Qt,QTimer,QEvent,QPoint
from PyQt6.QtGui import QFont,QTextOption,QInputMethodEvent,QTextCursor
from PyQt6.QtWidgets import QPlainTextEdit,QToolTip,QApplication,QWidget
from images import ne_sticky as notes


class InlineEditor(QPlainTextEdit):
    def __init__(self,canvas,item):
        scroll=getattr(canvas.window(),'scroll',None)
        host=scroll.viewport() if scroll and scroll.viewport().isAncestorOf(canvas) else canvas
        # The GPU surface is a sibling of the canvas in the scroll viewport.
        # A canvas child stays underneath it, even after child.raise_().
        super().__init__(host)
        self.canvas=canvas;self.selection=canvas.selected_image;self.done=False;self._preedit=''
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled,True)
        self.setInputMethodHints(Qt.InputMethodHint.ImhNone)
        self.setAccessibleName('便签原位文字编辑')
        self.setCursorWidth(2)
        self.viewport().setCursor(Qt.CursorShape.IBeamCursor)
        self.setToolTip('点击外部应用；Esc 取消；Ctrl+Enter 应用；Ctrl+G 自动增高')
        style=item['sticky'];self.setPlainText(style['text'])
        self.sync_geometry()
        option=self.document().defaultTextOption()
        option.setAlignment({'left':Qt.AlignmentFlag.AlignLeft,'center':Qt.AlignmentFlag.AlignHCenter,'right':Qt.AlignmentFlag.AlignRight}[style['alignment']])
        self.document().setDefaultTextOption(option)
        self.setStyleSheet('QPlainTextEdit{background:'+style['background']+';color:'+style['color']+';border:2px solid #2563eb;padding:6px;}')
        self.textChanged.connect(self.check_fit)
        QApplication.instance().installEventFilter(self)
        canvas.destroyed.connect(self.canvas_destroyed)
        self.moveCursor(QTextCursor.MoveOperation.End)
        self.show();self.raise_();self.setFocus();self.ensureCursorVisible()

    def sync_geometry(self):
        if self.done:return
        canvas=self.canvas;page=self.selection[0]
        item=canvas.editableImageItem(*self.selection)
        if not item:return
        style=item['sticky'];dw,dh=canvas.draw_sizes[page];nw,nh=canvas.editPageSize(page)
        (bx,by,bw,bh),_=notes.layout(style['arrow'],item['width'],item['height'])
        # takeWidget() can temporarily detach the canvas during document
        # replacement. Global mapping remains valid across that transition.
        top_left=self.parentWidget().mapFromGlobal(canvas.mapToGlobal(QPoint(round(canvas.pageLeft(page)+(item['x']+bx)*dw/nw),
                         round(canvas.pageTop(page)+(item['y']+by)*dh/nh))))
        self.setGeometry(top_left.x(),top_left.y(),
                         max(40,round(bw*dw/nw)),max(40,round(bh*dh/nh)))
        font=QFont();font.setPixelSize(max(8,round(style['size']*dw/nw)))
        font.setBold(style['bold']);font.setItalic(style['italic']);font.setUnderline(style['underline']);self.setFont(font)
        self.ensureCursorVisible();self.viewport().update()
        # The GPU surface and the floating bar are siblings in the viewport;
        # keep the live editor above them after every geometry refresh.
        self.raise_()

    def focusInEvent(self,event):
        super().focusInEvent(event)
        if hasattr(self,'canvas'):sync_editing_status(self.canvas)

    def canvas_destroyed(self):
        self.done=True
        QApplication.instance().removeEventFilter(self)
        self.hide();self.deleteLater()

    def eventFilter(self,obj,event):
        if self.done:return False
        if obj in (self.canvas,self.parentWidget()) and event.type() in (QEvent.Type.Move,QEvent.Type.Resize,QEvent.Type.Show):
            self.sync_geometry()
        # Application filters also see QWindow and other QObject receivers.
        # The native event is followed by its QWidget event; only that widget
        # delivery should decide whether an outside click commits the draft.
        if (event.type()==QEvent.Type.MouseButtonPress and isinstance(obj,QWidget)
                and obj.window() is self.window() and obj is not self and not self.isAncestorOf(obj)):
            return not self.commit()
        if (event.type()==QEvent.Type.ShortcutOverride and self._preedit
                and isinstance(obj,QWidget) and (obj is self or self.isAncestorOf(obj))):
            event.accept();return True
        if event.type()==QEvent.Type.ShortcutOverride and event.modifiers() & Qt.KeyboardModifier.ControlModifier and event.key()==Qt.Key.Key_S:
            if not self.commit():event.accept();return True
            return False
        return False

    def check_fit(self):
        if self._preedit:return
        item=notes.selected(self.canvas)
        if item:
            try:notes.render(dict(item['sticky'],text=self.toPlainText()),item['width'],item['height'])
            except ValueError as exc:
                QToolTip.showText(self.mapToGlobal(self.rect().bottomLeft()),str(exc)+'；Ctrl+G 自动增高',self)

    def commit(self,grow=False):
        if self.done:return True
        if self._preedit:
            # Ask the platform IME to confirm its candidate before reading the
            # document. A pending/asynchronous composition must keep the editor.
            QApplication.inputMethod().commit()
            if self._preedit:return False
        c=self.canvas
        if c.selected_image!=self.selection:return False
        item=notes.selected(c)
        if not item:return False
        original=item['height'];candidate=original
        style=dict(item['sticky'],text=self.toPlainText())
        try:
            if grow:
                maximum=c.editPageSize(self.selection[0])[1]-item['y']
                while True:
                    try:notes.render(style,item['width'],candidate);break
                    except ValueError:
                        if candidate>=maximum:raise
                        candidate=min(maximum,candidate+20)
            # Include height and text in one undo record.
            before=c.imageState()
            item['height']=candidate
            try:
                blob=notes.render(style,item['width'],candidate)
            except Exception:
                item['height']=original;raise
            import hashlib
            digest=hashlib.sha256(blob).hexdigest()
            c.image_layers.assets[digest]=blob;item.update(sticky=style,asset=digest)
            if before!=c.imageState():c.edits.record_external(before,c.imageState(),c.restoreImageState)
            self.finish()
            c.clearCache();c.editsChanged.emit();c.update();return True
        except ValueError as exc:
            QToolTip.showText(self.mapToGlobal(self.rect().bottomLeft()),str(exc)+'；Ctrl+G 自动增高，Esc 取消',self)
            QTimer.singleShot(0,lambda:None if self.done else self.setFocus());return False

    def contextMenuEvent(self,event):
        menu=self.createStandardContextMenu()
        menu.addSeparator()
        menu.addAction('自动增高并应用（Ctrl+G）',lambda:self.commit(grow=True))
        menu.exec(event.globalPos());menu.deleteLater()

    def finish(self):
        self.done=True
        QApplication.instance().removeEventFilter(self)
        self.hide();self.canvas._sticky_inline=None;self.deleteLater()
        sync_editing_status(self.canvas)

    def focusOutEvent(self,event):
        # Candidate windows and language switching may temporarily take focus.
        # Explicit clicks in the document window are handled by eventFilter.
        if not self._preedit and event.reason() in (Qt.FocusReason.TabFocusReason,Qt.FocusReason.BacktabFocusReason):self.commit()
        super().focusOutEvent(event)
        # FocusWidget changes after the focus-out callback has returned.
        QTimer.singleShot(0,lambda:None if self.done else sync_editing_status(self.canvas))

    def inputMethodEvent(self,event):
        self._preedit=event.preeditString()
        super().inputMethodEvent(event)

    def keyPressEvent(self,event):
        if self._preedit:
            if event.key()==Qt.Key.Key_Escape:
                QApplication.inputMethod().reset()
                self._preedit='';super().inputMethodEvent(QInputMethodEvent('',[]))
                event.accept();return
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier and event.key() in (Qt.Key.Key_Return,Qt.Key.Key_Enter,Qt.Key.Key_G,Qt.Key.Key_S):
                event.accept();return
            super().keyPressEvent(event);return
        if event.key()==Qt.Key.Key_Escape:
            self.finish();self.canvas.setFocus();return
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            if event.key() in (Qt.Key.Key_Return,Qt.Key.Key_Enter):self.commit();return
            if event.key()==Qt.Key.Key_G:self.commit(grow=True);return
        super().keyPressEvent(event)


def begin_edit(canvas):
    old=getattr(canvas,'_sticky_inline',None)
    if old is not None:
        if sip.isdeleted(old) or not old.isVisible():
            # A hidden leftover used to swallow later double-clicks by only
            # focusing an invisible widget.
            old.done=True
            QApplication.instance().removeEventFilter(old)
            old.hide();old.deleteLater();canvas._sticky_inline=None
        else:
            activate_editor(canvas,old);return
    item=notes.selected(canvas)
    if item and 'rich' in item['sticky'] and not item['locked']:
        from ui.ne_rich_editor import edit
        edit(canvas);return
    if item and not item['locked']:
        canvas.finishGesture();canvas._sticky_inline=InlineEditor(canvas,item)
        activate_editor(canvas,canvas._sticky_inline)


def activate_editor(canvas,editor):
    """Restore the field, secondary controls and floating bar together.

    A double-click can arrive after the press handler has hidden the floating
    bar. Creating the inline editor alone then leaves only its caret visible.
    Toolbar sync raises the bar, so the editor must be raised again afterwards.
    """
    def settle():
        if sip.isdeleted(editor) or editor.done:return
        sync_editing_status(canvas)
        if not editor.isVisible():editor.show()
        editor.raise_();editor.setFocus();editor.ensureCursorVisible()
    sync_editing_status(canvas)
    if sip.isdeleted(editor) or editor.done:return
    editor.sync_geometry();editor.show();editor.raise_();editor.setFocus()
    editor.ensureCursorVisible()
    # Let the current double-click finish dispatching, then put the editor
    # above the toolbar that the same event may have just re-shown.
    QTimer.singleShot(0,settle)


def sync_editing_status(canvas):
    panel=getattr(canvas.window(),'editor_panel',None)
    controls=getattr(panel,'sticky_controls',None)
    if controls:controls.sync()
    view=getattr(canvas.window(),'editor_view',None)
    toolbar=getattr(view,'sticky_toolbar',None)
    if toolbar:toolbar.sync()


def commit_pending(canvas):
    editor=getattr(canvas,'_sticky_inline',None)
    return editor is None or editor.commit()
