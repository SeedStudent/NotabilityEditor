"""Promote legacy Viewer overlays to official native CreateBlock images.

The checked schema is recorded in core.ne_bundle_schema (CreateBlock/ImageAsset/
AssetMetadata). Existing tables and resource references remain byte-for-byte
in a relocated suffix, as in the native ink writer.
"""
import copy
import hashlib
import math
import struct
import time

import formats.ne_ntb as n
from formats.ne_native import Builder,NativeWriteError,read_structure


def _page_refs(buf,root,events,count):
    version=buf.u16(root.field(7)) if root.field(7) else None
    if root.slots!=8 or root.field(2) or version is None or version<18:
        raise NativeWriteError('此 NTB 页面版本尚未验证原生图片写入')
    layout=n.grouped_pdf_page_records(events,buf) or n.mixed_grouped_pdf_page_records(events,buf)
    from formats.ne_paper_graph import paper_graph
    layout=paper_graph(events,buf,version) or layout
    if layout:
        refs=[(0,*ref) for ref in layout['references']]
    else:
        layout=n.native_paper_page_records(events,buf,version)
        signature=n.native_paper_range_signature(events,buf,version)
        records=n.page_records(events,buf)
        allocated=n.document_page_count(events,buf)
        if layout:
            refs=[(0,r['id'],r.get('page_index',0)) for r in layout['records']]
        elif signature:
            group,total=signature
            template=n.document_paper_template(events,buf)
            total=1 if n._known_single_sheet_paper(events,buf,total,records,template) else total
            refs=[(0,group,index) for index in range(total)]
        elif version>=19 and records and allocated<=len(records):
            refs=[(0,r['id'],0) for r in records]
        else:
            ranges=[(buf.u32(e.field(0)+4),n.field_u32(buf,n.payload_table(buf,e),2))
                    for _,e in events if buf.data[e.field(4)]==3
                    and n.field_u32(buf,n.payload_table(buf,e),2)]
            if len(ranges)!=1:
                raise NativeWriteError('无法确定插入图片的原生页面引用')
            group,total=ranges[0]
            refs=[(0,group,index) for index in range(total)]
    if len(refs)!=count or len(set(refs))!=count:
        raise NativeWriteError('图片页数与原生页面引用不一致')
    return refs


def embed_images(data,pages,assets):
    """Return (native bundle, official ZIP assets), without private overlays."""
    if not any(page['images'] for page in pages):return data,{}
    from images.ne_sticky import directions,arrow_records,layout,render
    native_pages=copy.deepcopy(pages)
    supplied_assets=dict(assets)
    sticky_sources={}
    for page,record in enumerate(native_pages):
        for index,image in enumerate(record['images']):
            if 'sticky' not in image:continue
            style=image['sticky'];arrows=directions(style['arrow'])
            (bx,by,bw,bh),_=layout(style['arrow'],image['width'],image['height'])
            body=render(dict(style,arrow=[]),bw,bh)
            digest=hashlib.sha256(body).hexdigest()
            supplied_assets[digest]=body
            native=dict(image,asset=digest,x=float(image['x']+bx),y=float(image['y']+by),
                        width=float(bw),height=float(bh),_sticky_source=copy.deepcopy(image))
            record['images'][index]=native
            sticky_sources[native['id']]=copy.deepcopy(image)
    referenced={item['asset'] for page in native_pages for item in page['images']}
    assets={digest:supplied_assets[digest] for digest in referenced}
    buf,root,events=read_structure(data)
    refs=_page_refs(buf,root,events,len(pages))
    page_by_ref={ref:page for page,ref in enumerate(refs)}
    state=n.native_image_event_state(events,buf)
    ids=set();last_time=0;native=[[] for _ in pages]
    for _,event in events:
        ref=event.field(0)
        if not ref or not buf.valid(ref,8):raise NativeWriteError('原生事件缺少编号')
        actor,ident=struct.unpack_from('<2I',data,ref)
        if actor or ident in ids:raise NativeWriteError('多作者或重复事件编号尚未验证图片写入')
        ids.add(ident)
        stamp=event.field(1)
        timestamp=struct.unpack_from('<Q',data,stamp)[0] if stamp else 0
        last_time=max(last_time,timestamp)
        kind=data[event.field(4)]
        if kind not in (15,18,22):continue
        payload=n.payload_table(buf,event)
        at=payload.field(2 if kind==22 else 0) if payload else 0
        if not at or not buf.valid(at,12):raise NativeWriteError('原生内容缺少页面引用')
        page=page_by_ref.get(struct.unpack_from('<3I',data,at))
        if page is None:continue
        slot={15:14,18:12,22:9}[kind]
        z=payload.field(slot)
        z=struct.unpack_from('<Q',data,z)[0] if z else timestamp
        native[page].append((ident,state.get(ident,{}).get('z_index',z)))
    encoded={};image_sizes={}
    import fitz
    for digest,blob in assets.items():
        pixmap=fitz.Pixmap(blob)
        if not blob.startswith(b'\x89PNG\r\n\x1a\n') or pixmap.width<=0 or pixmap.height<=0:
            raise NativeWriteError('插入图片不是有效 PNG')
        content_hash=hashlib.sha512(blob).digest()
        name='assets/'+content_hash.hex()+'.png'
        encoded[name]=blob
        image_sizes[digest]=(content_hash,pixmap.width,pixmap.height,len(blob))
    operations=[];promoted=[]
    for page,record in enumerate(native_pages):
        by_id={image['id']:image for image in record['images']}
        pivot=record['stack'].index('ink')
        below=record['stack'][:pivot];above=record['stack'][pivot+1:]
        existing=native[page]
        low=min((z for _,z in existing),default=len(below))
        high=max((z for _,z in existing),default=len(below))
        if low<len(below) or high+len(above)>=2**64:
            # Make space around the existing native scene while preserving
            # its relative order. Unknown/opaque native tables are untouched.
            for rank,(ident,_) in enumerate(sorted(existing,key=lambda v:(v[1],v[0]))):
                operations.append(('layer',ident,len(below)+rank))
            low=len(below);high=low+max(0,len(existing)-1)
        for index,identifier in enumerate(below):
            operations.append(('image',page,by_id[identifier],low-len(below)+index))
        for index,identifier in enumerate(above):
            operations.append(('image',page,by_id[identifier],high+index+1))
    # Locked placements get the same verified ModifyBlock lock event as
    # the regular native-image editor, rather than an inferred inline flag.
    count=(len(events)+len(operations)
           +sum(bool(image.get('locked')) for page in native_pages for image in page['images'])
           +sum(len(directions(image['sticky']['arrow']))
                for page in native_pages for image in page['images'] if 'sticky' in image))
    from formats.ne_rich_native import extra_count,write as write_rich
    count+=sum(extra_count(i['sticky']) for page in native_pages for i in page['images'] if 'rich' in i.get('sticky',{}))
    builder=Builder();builder.data=bytearray(data[:root.offset+root.osize])
    vector=builder.vector(bytes(4*count),count)
    builder.uoffset(root.field(6),vector)
    offsets=[];sequence=max(ids)+1;timestamp=max(int(time.time()*1000),last_time+1)
    def envelope(kind):
        nonlocal sequence,timestamp
        if sequence>=2**32:raise NativeWriteError('原生事件编号耗尽')
        ident=sequence;sequence+=1
        event,slots=builder.table(6,{0:(struct.pack('<2I',0,ident),4),
            1:(struct.pack('<Q',timestamp),8),4:(bytes((kind,)),1),5:(bytes(4),4)})
        timestamp+=1;offsets.append(event)
        return ident,slots[5]
    def string(text):
        blob=text.encode('utf-8')
        return builder.vector(blob+b'\0',len(blob))
    promoted_connectors={};promoted_z={}
    connector_operations=[]
    for operation in operations:
        if operation[0]=='layer':
            _,ident,z=operation
            _,target=envelope(24)
            table,slots=builder.table(1,{0:(bytes(4),4)})
            builder.uoffset(target,table)
            positions=builder.vector(bytes(4),1);builder.uoffset(slots[0],positions)
            position,_=builder.table(6,{0:(struct.pack('<2I',0,ident),4),5:(struct.pack('<Q',z),8)})
            builder.uoffset(positions+4,position)
            continue
        _,page,image,z=operation
        promoted_z[image['id']]=z
        if 'rich' in image.get('sticky',{}):
            ident=write_rich(builder,envelope,refs[page],image,z)
        else:
            content_hash,width,height,size=image_sizes[image['asset']]
            ident,target=envelope(22)
            table,slots=builder.table(12,{
                0:(b'\x01',1),2:(struct.pack('<3I',*refs[page]),4),
                3:(struct.pack('<2f',image['x'],image['y']),4),
                6:(struct.pack('<2f',image['width'],image['height']),4),
                9:(struct.pack('<Q',z),8),10:(bytes(4),4),
                11:(struct.pack('<4f',0,0,width,height),4),
            })
            builder.uoffset(target,table)
            asset,asset_slots=builder.table(2,{0:(bytes(4),4),1:(struct.pack('<2f',width,height),4)})
            builder.uoffset(slots[10],asset)
            metadata,metadata_slots=builder.table(4,{0:(content_hash,4),1:(bytes(4),4),2:(bytes(4),4),3:(struct.pack('<I',size),4)})
            builder.uoffset(asset_slots[0],metadata)
            builder.uoffset(metadata_slots[1],string('Image.png'))
            builder.uoffset(metadata_slots[2],string('image/png'))
        promoted.append((ident,image))
        if image.get('locked'):
            _,target=envelope(23)
            table,slots=builder.table(18,{0:(bytes(4),4),17:(b'\x01',1)})
            builder.uoffset(target,table)
            builder.uoffset(slots[0],builder.vector(struct.pack('<2I',0,ident),1,alignment=4))
        if 'sticky' in image:
            promoted_connectors[image['id']]=[]
            connector_operations.extend(
                (page,ident,image,index,direction)
                for index,direction in enumerate(directions(image['sticky']['arrow'])))
    page_records=n.page_records(events,buf)
    def page_dimensions(page):
        record=page_records[page] if page<len(page_records) else None
        try:return float(record.get('width',595.)),float(record.get('height',842.))
        except AttributeError:return 595.,842.
    occurrence={}
    native_ids={image['id']:ident for ident,image in promoted}
    for page,image_id,image,index,direction in connector_operations:
        side=direction.split('-')[0]
        key=(image['id'],side);rank=occurrence.get(key,0);occurrence[key]=rank+1
        x,y,w,h=image['x'],image['y'],image['width'],image['height']
        page_width,page_height=page_dimensions(page)
        gap=72.+16.*rank
        jitter=12.*(index%5)
        if side=='right':end=(x+w+gap+jitter,y+h/2+jitter)
        elif side=='left':end=(x-gap-jitter,y+h/2+jitter)
        elif side=='up':end=(x+w/2+jitter,y-gap-jitter)
        else:end=(x+w/2+jitter,y+h+gap+jitter)
        end=(max(8.,min(page_width-8.,end[0])),max(8.,min(page_height-8.,end[1])))
        endpoint=arrow_records(image['sticky']['arrow'])[index]
        if isinstance(endpoint,dict):end=(x+w*endpoint['x'],y+h*endpoint['y'])
        from images.ne_connector_model import options,uv_point
        appearance=options(image,index)
        target_id=endpoint.get('target_id') if isinstance(endpoint,dict) else None
        attached=target_id in native_ids
        ident,target=envelope(32)
        rgb=bytes.fromhex(appearance['color'].lstrip('#'))
        payload,slots=builder.table(15,{
            0:(bytes([3]),1),1:(bytes(4),4),2:(bytes([3 if attached else 2]),1),3:(bytes(4),4),
            4:(bytes([{'straight':2,'elbow':0,'curve':1}[appearance['path']]]),1),
            5:(bytes(4),4),
            6:(bytes([2 if appearance['start_cap']=='arrow' else 0]),1),
            7:(bytes([2 if appearance['end_cap']=='arrow' else 0]),1),8:(bytes([0]),1),9:(bytes([{'solid':1,'dash':2,'dot':3}[appearance['dash']]]),1),
            10:(rgb+bytes([255]),1),11:(struct.pack('<f',appearance['width']),4),
            12:(struct.pack('<Q',promoted_z[image['id']]),8),
            13:(bytes([int(bool(image.get('locked')))]),1),
        })
        builder.uoffset(target,payload)
        bends=appearance.get('bends') or []
        if bends:
            raw=b''.join(struct.pack('<b3xf',int(bend['pin']),float(bend['offset'])) for bend in bends)
            bend_vector=builder.vector(raw,len(bends),alignment=4)
            builder.uoffset(slots[5],bend_vector)
        builder.align(4)
        start_uv=uv_point(side,float(appearance.get('start_pos',.5)))
        start=builder.add(struct.pack('<2I2f',0,image_id,*start_uv))
        builder.uoffset(slots[1],start)
        builder.align(4)
        if attached:
            uv=uv_point(endpoint['target_side'],float(endpoint.get('target_pos',.5)))
            finish=builder.add(struct.pack('<2I2f',0,native_ids[target_id],*uv))
        else:
            finish=builder.add(struct.pack('<3I2f',*refs[page],*end))
        builder.uoffset(slots[3],finish)
        promoted_connectors[image['id']].append(ident)
    builder.align(8);shift=len(builder.data);builder.add(data)
    for slot in (3,5):
        field=root.field(slot)
        if field:builder.uoffset(field,field+buf.u32(field)+shift)
    for index,(offset,_) in enumerate(events):builder.uoffset(vector+4+4*index,offset+shift)
    for index,offset in enumerate(offsets,len(events)):builder.uoffset(vector+4+4*index,offset)
    result=bytes(builder.data)
    verify,_,written=read_structure(result)
    if len(written)!=count or result[shift:]!=data:
        raise NativeWriteError('原生图片事件保存校验失败')
    states=n.native_image_event_state(written,verify)
    for ident,image in promoted:
        if bool(states.get(ident,{}).get('locked',False))!=bool(image.get('locked')):
            raise NativeWriteError('原生图片锁定状态校验失败')
    expected_connectors={value for values in promoted_connectors.values() for value in values}
    if expected_connectors:
        found=set()
        for _,event in written:
            ref,kind=event.field(0),event.field(4)
            if ref and kind and verify.valid(ref,8) and result[kind]==32:
                found.add(verify.u32(ref+4))
        if not expected_connectors<=found:
            raise NativeWriteError('便签原生箭头保存校验失败')
    from images.ne_sticky import MANIFEST,metadata
    if any('sticky' in image for _,image in promoted):
        encoded[MANIFEST]=metadata([(ident,i) for ident,i in promoted if 'rich' not in i.get('sticky',{})],assets,native_pages,promoted_connectors)
    from formats.ne_rich_native import MANIFEST as RICH_MANIFEST,metadata as rich_metadata
    if any('rich' in i.get('sticky',{}) for _,i in promoted):encoded[RICH_MANIFEST]=rich_metadata(promoted,promoted_connectors)
    return result,encoded
