"""Durable intents close the file/index gap. Ambiguous files are never deleted."""
from copy import deepcopy
import json
import os
from pathlib import Path
import uuid
from .storage import write_atomic


def stamp(path):
    info=Path(path).stat()
    return [info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns]


class FileJournal:
    def __init__(self,store):
        self.directory=store.path.with_name(store.path.stem+'-operations')

    def begin(self,kind,source,target,entry):
        value=dict(schema=1,kind=kind,source=str(Path(source).resolve()),
                   target=str(Path(target).resolve()) if target else None,
                   stamp=stamp(source),entry=deepcopy(entry))
        self.directory.mkdir(parents=True,exist_ok=True)
        path=self.directory/(uuid.uuid4().hex+'.json')
        write_atomic(path,json.dumps(value,ensure_ascii=False).encode('utf8'))
        return path

    def finish(self,path):
        try:
            path.unlink(missing_ok=True)
            from core.ne_durable import sync_directory
            sync_directory(self.directory)
        except OSError:
            # A completed file/index transaction remains committed even when
            # intent cleanup is denied. Startup can reconcile it again.
            from infrastructure.ne_diagnostics import emit
            emit('library_intent_cleanup_pending',level='WARNING')

    def begin_import(self,stage,target):
        value=dict(schema=1,kind='import',source=str(Path(target).resolve()),
                   target=str(Path(target).resolve()),stamp=stamp(stage),
                   entry=dict(path=str(Path(target).resolve()),category='',opened=0))
        self.directory.mkdir(parents=True,exist_ok=True)
        path=self.directory/(uuid.uuid4().hex+'.json')
        write_atomic(path,json.dumps(value,ensure_ascii=False).encode('utf8'))
        return path

    def retire(self,notes):
        from .library import identity
        if not self.directory.exists():return
        for path in self.directory.glob('*.json'):
            try:
                value=json.loads(path.read_text('utf8'));kind=value['kind']
                target=Path(value['target']) if value['target'] else None
                if kind in ('move','import') and target and identity(target) in notes:
                    if target.exists() and stamp(target)==value['stamp']:self.finish(path)
                elif kind=='trash' and identity(value['source']) not in notes and not Path(value['source']).exists():
                    self.finish(path)
            except (OSError,ValueError,KeyError,TypeError):pass

    def recover(self,library):
        from .library import identity
        from .operations import rename_file
        messages=[];changed=False
        if not self.directory.exists():return messages,changed
        for path in sorted(self.directory.glob('*.json')):
            if not path.exists():continue  # A committed recovery retired it.
            try:
                value=json.loads(path.read_text('utf8'))
                if value.get('schema')!=1 or value.get('kind') not in ('move','trash','import'):
                    raise ValueError('Unknown intent')
                source=Path(value['source']);target=Path(value['target']) if value['target'] else None
                if not source.is_absolute() or (target and not target.is_absolute()):raise ValueError('Invalid path')
                if source.suffix.lower() not in ('.ntb','.note'):raise ValueError('Invalid note')
                entry=value['entry']
                if identity(entry['path'])!=identity(source):raise ValueError('Invalid reference')
                notes=library.data['notes'];old=identity(source)
                if value['kind']=='import':
                    from .library import library_directory
                    if not source.resolve().is_relative_to(library_directory().resolve()):raise ValueError('Outside library')
                    if source.exists():
                        if stamp(source)!=value['stamp']:raise ValueError('File identity changed')
                        if old not in notes:
                            notes[old]=entry;library.commit();changed=True
                            messages.append('已找回导入中断后保留的笔记，放入未分类。')
                    self.finish(path)
                elif value['kind']=='move':
                    if target is None or target.suffix.lower()!=source.suffix.lower():raise ValueError('Invalid target')
                    if target.exists() and stamp(target)==value['stamp'] and not source.exists():
                        if identity(target) in notes:
                            self.finish(path)  # Index commit completed before interruption.
                        elif old in notes:
                            rename_file(target,source)  # QFile refuses an existing target.
                            self.finish(path);messages.append('已恢复一次中断的笔记移动。')
                        else:raise ValueError('Reference changed')
                    elif source.exists() and stamp(source)==value['stamp'] and not target.exists():
                        self.finish(path)  # Intent written; movement never happened or rolled back.
                    else:raise ValueError('File identity changed')
                else:
                    if source.exists():
                        if stamp(source)!=value['stamp']:raise ValueError('File identity changed')
                        if old not in notes:
                            notes[old]=entry;changed=True
                            messages.append('删除曾被中断，已保留文件并恢复笔记库记录。')
                        # Persist the restored index before removing its intent.
                        if changed:library.commit()
                        self.finish(path)
                    elif old not in notes:self.finish(path)
                    else:raise ValueError('Missing file still referenced')
            except (OSError,ValueError,KeyError,TypeError):
                messages.append('检测到未完成的笔记操作，相关文件及恢复记录已保留，请检查笔记位置。')
        return messages,changed
