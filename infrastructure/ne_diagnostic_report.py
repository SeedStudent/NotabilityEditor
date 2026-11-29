"""Offline, escaped and bounded report derived solely from structured events."""
import html
import json


def write_report(archive, records, status):
    records.sort(key=lambda r: (r.get('monotonic_ns', 0), r.get('event_id', 0)))
    operations = {}
    errors = []
    stacks = []
    excerpts = {}
    for record in records:
        identifier = record.get('operation_id')
        if record.get('event') == 'stack_snapshot':
            stacks.append(record)
        if record.get('level') in ('ERROR', 'CRITICAL'):
            errors.append(record)
        if identifier is None:
            continue
        key = str(identifier)
        excerpt = excerpts.setdefault(key, [])
        if len(excerpt) < 200:
            excerpt.append(record)
        item = operations.setdefault(key, dict(operation_id=identifier, outcome='unknown',
            name=None, parent_operation_id=None, events=0, errors=0))
        item['events'] += 1
        if record.get('level') in ('ERROR', 'CRITICAL'):
            item['errors'] += 1
        if record.get('event') == 'operation_start':
            item.update(name=record.get('name'), parent_operation_id=record.get('parent_operation_id'),
                        started_ns=record.get('monotonic_ns'))
        elif record.get('event') == 'operation_end':
            item.update(outcome=record.get('outcome', 'unknown'), elapsed_ms=record.get('elapsed_ms'),
                        ended_ns=record.get('monotonic_ns'))
    archive.writestr('events.jsonl', '\n'.join(json.dumps(r, ensure_ascii=True) for r in records)+'\n')
    archive.writestr('operations.json', json.dumps(list(operations.values()), indent=2))
    archive.writestr('stacks.json', json.dumps(stacks, indent=2))
    escape = lambda value: html.escape(str(value))
    rows = ''.join('<tr>'+''.join('<td>'+escape(item.get(k))+'</td>' for k in
        ('operation_id', 'parent_operation_id', 'name', 'outcome', 'elapsed_ms', 'errors'))+'</tr>'
        for item in operations.values())
    error_rows = ''.join('<li>'+escape({k:r.get(k) for k in
        ('code','level','operation_id','source','line','error_type')})+'</li>' for r in errors)
    # All resources inline; no scripts, network, external fonts or user HTML.
    page = '''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>NotabilityEditor 日志与诊断</title><style>body{font:15px system-ui;margin:32px;color:#203047}
table{border-collapse:collapse;width:100%}td,th{border:1px solid #ccd5df;padding:8px}pre{white-space:pre-wrap}
details{margin:16px 0}h1{font-size:24px}</style><h1>日志与诊断报告</h1>
<p>仅覆盖本次会话已保留的事件。未知、returned 或缺少结束事件均不能证明操作成功。</p>'''
    page += '<h2>采集完整性</h2><pre>'+escape(json.dumps(status, ensure_ascii=False, indent=2))+'</pre>'
    page += '<h2>错误与严重错误</h2><ul>'+error_rows+'</ul><h2>操作结果</h2>'
    page += '<table><tr><th>操作</th><th>父操作</th><th>名称</th><th>结果</th><th>耗时 ms</th><th>错误数</th></tr>'+rows+'</table>'
    # Limit browser size while preserving the full machine-readable events file.
    for identifier, item in operations.items():
        selected = excerpts[identifier]
        page += '<details><summary>操作 '+escape(identifier)+' · '+escape(item['name'])+'</summary><pre>'
        page += escape('\n'.join(json.dumps(r, ensure_ascii=False) for r in selected))+'</pre></details>'
    page += '<p>每项最多展示 200 条，完整保留事件见 events.jsonl；函数关联见 call_id / parent_call_id。</p></html>'
    archive.writestr('summary.html', page)
