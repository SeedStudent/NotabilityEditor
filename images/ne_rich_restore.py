"""Promote native text into editable local drafts; native events remain authority."""
import copy,hashlib,json
from zipfile import ZipFile
from images import ne_sticky as notes
from formats.ne_rich_native import MANIFEST

def _native_matches(saved, native):
    """Restore source only when native text and visible run formatting still match."""
    if saved.get('text')!=native.get('text'):return False
    def flatten(blocks):
        out=[]
        for block in blocks:
            for run in block['runs']:
                fmt=(bool(run.get('bold')),bool(run.get('italic')),bool(run.get('underline')),
                     bool(run.get('strike')),run['color'].lower(),(run.get('highlight') or '').lower(),
                     round(float(run['size']),2),run.get('family','Arial'),bool(run.get('sup')),
                     bool(run.get('sub')),bool(run.get('code')),run.get('link') or '')
                out.extend((ch,fmt) for ch in run['text'])
            out.append(('\n',None))
        return out
    def shape(blocks):
        return [(b.get('align','left'),b.get('list','none'),
                 int(b.get('indent',1)) if b.get('list') in ('bullet','number','check') else 0,
                 bool(b.get('checked')) if b.get('list')=='check' else None,
                 (b.get('language') or 'plaintext') if b.get('list')=='codeblock' else None)
                for b in blocks]
    try:
        return flatten(saved['rich'])==flatten(native['rich']) and shape(saved['rich'])==shape(native['rich'])
    except (KeyError,TypeError,ValueError):return False

def restore(canvas):
    canvas.rich_text_ids=set()
    if not canvas.archive_path or not canvas.archive_path.lower().endswith('.ntb'):return
    metadata={}
    with ZipFile(canvas.archive_path) as z:
        if MANIFEST in z.namelist():
            if z.getinfo(MANIFEST).file_size>8*1024*1024:raise ValueError('富文本清单过大')
            value=json.loads(z.read(MANIFEST))
            if value.get('version')!=1:raise ValueError('富文本清单版本不支持')
            metadata={r['event']:r for r in value['records']}
    for page,records in canvas.native_text.items():
        remaining=[]
        for r in sorted(records,key=lambda r:r.get('z_index',0)):
            if 'rich' not in r:remaining.append(r);continue
            meta=metadata.get(r['event_id'],{})
            style=dict(notes.DEFAULT,text=r['text'],rich=copy.deepcopy(r['rich']),background=r.get('background','#ffffff'))
            saved=meta.get('style',{})
            if saved:notes.validate(saved)
            style['arrow']=copy.deepcopy(saved.get('arrow',[]))
            if 'markdown' in saved and _native_matches(saved,r):
                style=copy.deepcopy(saved)
                style['background']=r.get('background',style['background'])
            geometry={k:r[k] for k in ('x','y','width','height')}
            try:blob=notes.render(style,geometry['width'],geometry['height'])
            except ValueError:remaining.append(r);continue
            digest=hashlib.sha256(blob).hexdigest();ident=meta.get('id','native-text-'+str(r['event_id']))
            layer=canvas.image_layers._page(page)
            if any(i['id']==ident for p in canvas.image_layers.pages.values() for i in p['images']):raise ValueError('富文本编号重复')
            layer['images'].append(dict(id=ident,asset=digest,locked=r.get('locked',False),sticky=style,**geometry));layer['stack'].append(ident)
            canvas.image_layers.assets[digest]=blob;canvas.rich_text_ids.add(r['event_id']);canvas.sticky_fallback_ids.add(r['event_id'])
            if not hasattr(canvas,'sticky_connector_ids'):canvas.sticky_connector_ids=set()
            canvas.sticky_connector_ids.update(meta.get('connectors',[]))
        canvas.native_text[page]=remaining
    canvas.image_layers.mark_saved()
