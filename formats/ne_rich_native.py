"""Native editable CreateBlock/InsertString/ModifyStyle writer.

Field layouts verified against the installed official desktop serializers.
Character indices are Unicode scalar indices (official Array.from(string)).
"""
import struct,json
from images.ne_rich_text import plain,validate

MANIFEST='NotabilityEditor/rich-text.json'
# Official ParagraphAlignment is one-based. Zero passes FlatBuffers decoding
# but is rejected by the official Lexical layout adapter, leaving a blank block.
ALIGNMENT_TO_NATIVE={'left':1,'center':2,'right':3}
# Official DecoratorStyle: None/Bullet/Number/CheckBox/BlockQuote/CodeBlock.
DECORATOR_TO_NATIVE={'none':0,'bullet':1,'number':2,'check':3,'blockquote':4,'codeblock':5}

def extra_count(style):
    from images.ne_markdown_compat import require_compatible
    require_compatible(style)
    blocks=style['rich']
    return (1+sum(bool(r['text']) for b in blocks for r in b['runs'])+len(blocks)
            +sum(b['list']=='check' for b in blocks)) if plain(blocks) else 0

def write(builder,envelope,ref,image,z):
    from images.ne_markdown_compat import require_compatible
    require_compatible(image['sticky'])
    blocks=image['sticky']['rich'];validate(blocks)
    ident,target=envelope(22)
    table,slots=builder.table(21,{2:(struct.pack('<3I',*ref),4),3:(struct.pack('<2f',image['x'],image['y']),4),
        6:(struct.pack('<2f',image['width'],image['height']),4),9:(struct.pack('<Q',z),8),
        15:(bytes(4),4),19:(struct.pack('<4f',12,12,12,12),4)})
    builder.uoffset(target,table)
    paper,_=builder.table(7,{0:(b'\0',1),4:(bytes.fromhex(image['sticky']['background'][1:])+b'\xff',1)})
    builder.uoffset(slots[15],paper)
    text=plain(blocks)
    if not text:return ident
    insertion,target=envelope(8)
    table,slots=builder.table(3,{1:(bytes(4),4),2:(struct.pack('<2I',0,ident),4)})
    builder.uoffset(target,table);encoded=text.encode('utf8');builder.uoffset(slots[1],builder.vector(encoded+b'\0',len(encoded)))
    def scalar(index):return struct.pack('<3I',0,insertion,index)
    def boundary(index,kind):return scalar(index)+bytes([kind,0,0,0])
    def set_value(parent,slot,raw,alignment=1):
        if raw is None:
            child,_=builder.table(1,{});builder.uoffset(parent[slot],child);return
        child,_=builder.table(1,{0:(raw,alignment)});builder.uoffset(parent[slot],child)
    def set_string(parent,slot,value):
        if value is None:
            child,_=builder.table(1,{});builder.uoffset(parent[slot],child);return
        child,cs=builder.table(1,{0:(bytes(4),4)});builder.uoffset(parent[slot],child)
        blob=value.encode('utf8');builder.uoffset(cs[0],builder.vector(blob+b'\0',len(blob)))
    position=0
    for b in blocks:
        start=position
        for r in b['runs']:
            if not r['text']:continue
            end=position+len(r['text']);_,target=envelope(12)
            fields={0:(boundary(position,0),4),1:(boundary(end-1,1),4),2:(struct.pack('<2I',0,ident),4)}
            fields.update({slot:(bytes(4),4) for slot in (3,4,5,6,7,8,9,10,11,12,13,14)})
            table,slots=builder.table(15,fields);builder.uoffset(target,table)
            for slot,key in ((3,'bold'),(4,'italic'),(5,'underline'),(11,'sup'),(12,'sub'),(13,'strike'),(14,'code')):
                set_value(slots,slot,bytes([int(bool(r.get(key)))]))
            set_value(slots,8,struct.pack('<f',r['size']),4)
            set_value(slots,9,bytes.fromhex(r['color'][1:])+b'\xff')
            set_value(slots,6,bytes.fromhex(r['highlight'][1:])+b'\xff' if r['highlight'] else None)
            set_string(slots,10,r.get('link') or None)
            child,cs=builder.table(1,{0:(bytes(4),4)});builder.uoffset(slots[7],child)
            family=r['family'].encode('utf8');builder.uoffset(cs[0],builder.vector(family+b'\0',len(family)))
            position=end
        _,target=envelope(13)
        fields={2:(bytes(4),4),3:(bytes(4),4),5:(bytes(4),4),7:(struct.pack('<2I',0,ident),4)}
        if start:fields[0]=(scalar(start-1),4)
        if position<len(text):fields[1]=(scalar(position),4)
        if b['list']=='codeblock':fields[8]=(bytes(4),4)
        table,slots=builder.table(10,fields);builder.uoffset(target,table)
        set_value(slots,3,bytes([ALIGNMENT_TO_NATIVE[b['align']]]))
        kind=b['list']
        set_value(slots,5,bytes([DECORATOR_TO_NATIVE[kind]]))
        indent=max(0,min(7,int(b.get('indent',1))-1)) if kind in ('bullet','number','check') else 0
        set_value(slots,2,bytes([indent]))
        if kind=='codeblock':
            language=b.get('language') or 'plaintext'
            lang_table,lang_slots=builder.table(1,{0:(bytes(4),4)});builder.uoffset(slots[8],lang_table)
            blob=language.encode('utf8');builder.uoffset(lang_slots[0],builder.vector(blob+b'\0',len(blob)))
        if kind=='check':
            _,target=envelope(28)
            fields={0:(struct.pack('<2I',0,ident),4),2:(bytes([int(bool(b.get('checked')))]),1)}
            if start:fields[1]=(scalar(start-1),4)
            table,slots=builder.table(3,fields);builder.uoffset(target,table)
        position+=1
    return ident

def metadata(promoted,connectors):
    records=[]
    for ident,item in promoted:
        if 'rich' not in item.get('sticky',{}):continue
        source=item.get('_sticky_source',item)
        records.append(dict(event=ident,id=item['id'],style=item['sticky'],geometry={k:source[k] for k in ('x','y','width','height')},connectors=connectors.get(item['id'],[])))
    return json.dumps(dict(version=1,records=records),ensure_ascii=False).encode('utf8')
