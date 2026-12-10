"""Local, self-contained one-page PDF templates; source documents stay untouched."""
from pathlib import Path
import hashlib
import os
import tempfile

import pymupdf

from core.ne_page_geometry import page_size


def template_directory():
    from platform_integration.ne_paths import data_directory
    return data_directory() / 'paper-templates'


def templates():
    folder = template_directory()
    return sorted(folder.glob('*.pdf'), key=lambda p: p.name.casefold()) if folder.exists() else []


def import_template(source, *, page=0):
    source = Path(source)
    if source.suffix.lower() not in ('.pdf', '.png', '.jpg', '.jpeg', '.webp', '.bmp'):
        raise ValueError('请选择 PDF 或图片模板')
    if source.stat().st_size > 64 * 1024 * 1024:
        raise ValueError('模板文件不能超过 64 MB')
    with pymupdf.open(source) as original:
        if original.needs_pass:
            raise ValueError('请先解除 PDF 密码')
        if not 0 <= page < original.page_count:
            raise ValueError('模板页码超出范围')
        if original.is_pdf:
            with pymupdf.open() as selected:
                selected.insert_pdf(original, from_page=page, to_page=page)
                data = selected.tobytes(garbage=4, deflate=True)
        else:
            data = original.convert_to_pdf()
    with pymupdf.open(stream=data, filetype='pdf') as checked:
        if checked.page_count != 1:
            raise ValueError('模板必须为单页')
        page_size(checked[0].rect.width, checked[0].rect.height)
    folder = template_directory()
    folder.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(data).hexdigest()[:16]
    name = ''.join(c for c in source.stem if c not in '<>:"/\\|?*' and ord(c) >= 32)[:60].strip(' .') or 'template'
    target = folder / (name + '-' + digest + '.pdf')
    if not target.exists():
        fd, temporary = tempfile.mkstemp(prefix='.template-', dir=folder)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    return target


def remove_template(path):
    path = Path(path)
    folder = template_directory().resolve()
    if path.is_symlink() or path.resolve().parent != folder or path.suffix.lower() != '.pdf':
        raise ValueError('模板路径无效')
    path.unlink()


def template_label(path):
    return Path(path).stem.rsplit('-', 1)[0]


def render_template_pdf(source, target, width, height, color):
    width, height = page_size(width, height)
    rgb = tuple(int(color[i:i+2], 16) / 255 for i in (1, 3, 5))
    with pymupdf.open(source) as template, pymupdf.open() as document:
        if template.needs_pass or template.page_count != 1:
            raise ValueError('模板须为未加密的单页 PDF')
        page = document.new_page(width=width, height=height)
        page.draw_rect(page.rect, color=None, fill=rgb)
        if template[0].get_contents():
            rect = template[0].rect
            rotation = (0 if (rect.width > rect.height) == (width > height)
                        else -90 if width > height else 90)
            page.show_pdf_page(page.rect, template, 0, keep_proportion=True, rotate=rotation)
        document.save(target, garbage=4, deflate=True)
