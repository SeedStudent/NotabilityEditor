"""A temporary import-compatibility warning, never an editing/write limit."""
from PyQt6.QtWidgets import QMessageBox

OFFICIAL_INK_WARNING_LIMIT=37_500


def save_stroke_count(prepared, snapshot):
    # The original bundle remains the save baseline throughout this session.
    # Add the cumulative snapshot delta, not the last saved file's count.
    count=getattr(prepared,'native_stroke_count',None)
    if count is None:
        from formats.ne_native import read_structure
        buf,_,events=read_structure(prepared.bundle_data)
        count=sum(bool(e.field(4)) and buf.data[e.field(4)]==15 for _,e in events)
        prepared.native_stroke_count=count
    return count+len(snapshot.data['added'])


def confirm_save_compatibility(parent, count):
    if count<=OFFICIAL_INK_WARNING_LIMIT:return True
    box=QMessageBox(parent)
    box.setWindowTitle('Notability 导入兼容性提示')
    box.setIcon(QMessageBox.Icon.Warning)
    box.setText(f'笔迹记录约 {count:,} 条，超过当前兼容性警戒值 {OFFICIAL_INK_WARNING_LIMIT:,} 条。')
    box.setInformativeText('保存后的文件可能无法导入官方 Notability，或导致官方客户端卡住。\n\n'
                           '你仍可在本软件中保存和继续编辑，所有笔迹都会保留。')
    box.setDetailedText('37,500 条是当前测试采用的暂定警戒值，并非官方公布的固定上限；'
                        '实际兼容性还受文件大小、笔迹复杂度和设备影响。\n'
                        '记录数按原文件中保留的笔迹与本次累计新增笔迹估算，'
                        '包含原文件保留的已擦除记录。页面重排或删除后的实际记录数可能不同。')
    proceed=box.addButton('继续保存',QMessageBox.ButtonRole.AcceptRole)
    cancel=box.addButton('取消保存',QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(proceed)
    box.setEscapeButton(cancel)
    box.exec()
    return box.clickedButton() is proceed
