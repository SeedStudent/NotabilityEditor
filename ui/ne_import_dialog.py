"""One cross-platform picker accepting notebook files and folders together."""
from pathlib import Path
from PyQt6.QtCore import QDir
from PyQt6.QtWidgets import QFileDialog,QDialog,QLabel,QDialogButtonBox,QAbstractItemView


class NotesImportDialog(QFileDialog):
    def __init__(self,parent=None):
        super().__init__(parent,'导入笔记')
        self.paths=()
        self.setOption(QFileDialog.Option.DontUseNativeDialog,True)
        self.setFileMode(QFileDialog.FileMode.ExistingFiles)
        self.setNameFilter('笔记文件 (*.ntb *.note)')
        self.setFilter(QDir.Filter.AllDirs|QDir.Filter.Files|QDir.Filter.NoDotAndDotDot)
        self.setLabelText(QFileDialog.DialogLabel.Accept,'导入所选')
        self.setLabelText(QFileDialog.DialogLabel.FileName,'笔记或文件夹：')
        self.resize(820,540)
        self.hint=QLabel('可同时选择 NTB / NOTE 文件和文件夹；双击文件夹进入，选中文件夹后点“导入所选”导入整个文件夹。')
        self.hint.setWordWrap(True)
        layout=self.layout()
        layout.addWidget(self.hint,layout.rowCount(),0,1,layout.columnCount())
        for view in self.findChildren(QAbstractItemView):
            if view.objectName() in ('listView','treeView'):
                view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
                view.selectionModel().selectionChanged.connect(self.refresh_accept)
        self.currentChanged.connect(self.refresh_accept)
        self.directoryEntered.connect(self.refresh_accept)

    def refresh_accept(self,*args):
        for box in self.findChildren(QDialogButtonBox):
            for button in box.buttons():
                if box.buttonRole(button)==QDialogButtonBox.ButtonRole.AcceptRole:
                    button.setEnabled(bool(self.selectedFiles()))

    def accept(self):
        paths=[]
        for name in self.selectedFiles():
            path=Path(name)
            if not (path.is_dir() or (path.is_file() and path.suffix.lower() in ('.ntb','.note'))):
                self.hint.setText('请选择存在的 NTB / NOTE 文件或文件夹。')
                return
            resolved=str(path.resolve())
            if resolved not in paths:paths.append(resolved)
        if not paths:return
        self.paths=tuple(paths)
        QDialog.accept(self)


def choose_import_paths(owner):
    dialog=NotesImportDialog(owner)
    return dialog.paths if dialog.exec()==QDialog.DialogCode.Accepted else ()
