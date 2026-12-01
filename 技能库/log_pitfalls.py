#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""运行后钩子：自动把运行日志里的异常追加到 PITFALLS.md。

用法: python log_pitfalls.py <run_live.log>
"""
import sys, os, re, time, json

SKILL_DIR = os.path.dirname(os.path.abspath(__file__))
PITFALLS  = os.path.join(SKILL_DIR, 'PITFALLS.md')
LEDGER    = os.path.join(SKILL_DIR, 'pitfall_ledger.json')

PATTERNS = [
    (r'no_input|聊天框未渲染|弹窗未出现',        'chat_dialog_not_rendered'),
    (r'写字失败|write_fail|写入失败',            'write_failed'),
    (r'404 Route Not Found|已下架|岗位不存在',   'job_delisted'),
    (r'安全验证|异常访问行为|BLOCKED',           'risk_control'),
    (r'未登录|登录态|need.login',                'login_lost'),
    (r'生成失败|gen_fail|请求失败|连不上',        'llm_unavailable'),
    (r'no_button|无按钮|btn-startchat',          'no_chat_button'),
    (r'超时|timeout|ContextLost',                'page_timeout'),
    (r'发送=disabled|send.*disable',             'send_disabled'),
]

def load_ledger():
    if os.path.isfile(LEDGER):
        try:
            return json.load(open(LEDGER, encoding='utf-8'))
        except Exception:
            pass
    return {}

def save_ledger(d):
    json.dump(d, open(LEDGER, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)

def classify(line):
    for pat, key in PATTERNS:
        if re.search(pat, line, re.IGNORECASE):
            return key
    return None

def scan(log_path):
    if not os.path.isfile(log_path):
        return {}
    hits = {}
    ctx = ''
    for raw in open(log_path, encoding='utf-8', errors='replace'):
        line = raw.rstrip()
        if ('✗' not in line) and ('⚠' not in line) and ('❌' not in line):
            m = re.search(r'\]\s*(.+)$', line)
            if m and len(m.group(1)) < 60:
                ctx = m.group(1).strip()[:40]
            continue
        key = classify(line)
        if key:
            hits.setdefault(key, []).append({'line': line.strip()[:200], 'company': ctx})
    return hits

def append_new(hits, ledger):
    today = time.strftime('%Y-%m-%d')
    new_keys = []
    for key, items in hits.items():
        cur = ledger.setdefault(key, {'first_seen': today, 'count': 0, 'samples': []})
        before = cur['count']
        cur['count'] += len(items)
        cur['last_seen'] = today
        for it in items[:2]:
            if it['line'] not in cur['samples']:
                cur['samples'] = (cur['samples'] + [it['line']])[-5:]
        if before == 0:
            new_keys.append(key)

    if new_keys:
        with open(PITFALLS, 'a', encoding='utf-8') as f:
            f.write('\n\n---\n\n')
            f.write('## 自动记录 %s（待补根因）\n\n' % today)
            f.write('> 由 log_pitfalls.py 自动捕获，请人工补全根因与解法。\n\n')
            for k in new_keys:
                f.write('### %s\n\n' % k)
                f.write('**现象**：\n')
                for it in hits[k][:3]:
                    tail = ('　（' + it['company'] + '）') if it['company'] else ''
                    f.write('- %s%s\n' % (it['line'], tail))
                f.write('\n**根因**：（待补）\n\n**解法**：（待补）\n\n**自检**：（待补）\n\n')
    save_ledger(ledger)
    return new_keys

def main():
    if len(sys.argv) < 2:
        print('用法: python log_pitfalls.py <run_live.log>')
        sys.exit(2)
    hits = scan(sys.argv[1])
    if not hits:
        print('本次无异常，PITFALLS.md 未改动')
        return
    ledger = load_ledger()
    new_keys = append_new(hits, ledger)
    print('扫描到异常 %d 条，涉及 %d 类' % (sum(len(v) for v in hits.values()), len(hits)))
    for k, v in hits.items():
        print('  %s %-28s %d 次' % ('[新]' if k in new_keys else '[旧]', k, len(v)))
    print('\n已追加 %d 类新坑' % len(new_keys) if new_keys else '\n均为已知坑，仅更新计数')

if __name__ == '__main__':
    main()
