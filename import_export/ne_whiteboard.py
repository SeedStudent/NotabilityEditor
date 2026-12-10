"""Atomic native whiteboard creation; drawing stays editable in official NTB."""
from import_export.ne_newnote import PaperPreset, create_newnote_ntb


def create_whiteboard_ntb(target, *, title='新建白板', color='#ffffff',
                          overwrite=False, progress=lambda _: None,
                          cancelled=lambda: False):
    return create_newnote_ntb(
        target, PaperPreset('whiteboard', '白板', 612., 792.), 'blank',
        color=color, overwrite=overwrite, progress=progress, cancelled=cancelled,
        whiteboard=True, title=title)
