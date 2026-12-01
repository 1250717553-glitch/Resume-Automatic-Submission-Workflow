#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""投递守卫：防重复 + 招呼语校验。"""
import os, re, json, time

_HERE = os.path.dirname(os.path.abspath(__file__))
_SKILL = os.path.dirname(os.path.dirname(_HERE))
LEDGER = os.path.join(_SKILL, 'assets', 'sent_ledger.json')

# 客套词（任意位置）
BANNED_KESHI = ['您好', '你好', '虽然我没有经验', '我对贵司', '还招人吗',
                '想请教', '想问问', '请问']

# 就业类型（任意位置禁止 —— 用户明确要求剔除）
BANNED_EMPLOYMENT = ['可实习', '兼职', '全职到岗', '每周到岗', '每周出勤',
                     '每周4天', '每周3天', '每周5天', '周4天', '周3天', '周5天',
                     '实习时长', '可实习时长']

# 身份标签（前15字禁止）
BANNED_IDENTITY_HEAD = ['2027届', '2027 届', '本科', '硕士', '应届生', '在校生', '硕士研究生']

# 学校与专业（任意位置禁止，除非 JD 要求）
BANNED_SCHOOL = ['南华大学', '南华', '土木水利', '给排水']


def load_ledger():
    if os.path.isfile(LEDGER):
        try:
            return json.load(open(LEDGER, encoding='utf-8'))
        except Exception:
            pass
    return {'version': 1, 'entries': []}


def save_ledger(d):
    os.makedirs(os.path.dirname(LEDGER), exist_ok=True)
    d['stats'] = {'total': len(d.get('entries', [])),
                  'last_run': time.strftime('%Y-%m-%d %H:%M:%S')}
    json.dump(d, open(LEDGER, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)


def _norm(link):
    return re.sub(r'[?#].*$', '', (link or '').strip()).rstrip('/')


SUFFIX_RE = re.compile(
    r'(公司|科技|集团|网络|信息|数据|智能|技术|传媒|教育|医疗|健康|银行|证券|资本|'
    r'软件|电子|互联|产品经理|HRBP|hr|HR|招聘|人事|经理|总监|总经理|专员|先生|女士)$')
NAME_RE = re.compile(r'^[\u4e00-\u9fa5]{2,3}(先生|女士)')


def _core(name):
    s = (name or '').strip()
    s = NAME_RE.sub('', s)
    for _ in range(3):
        s2 = SUFFIX_RE.sub('', s).strip()
        if s2 == s:
            break
        s = s2
    return s


def _name_hit(a, b):
    ca, cb = _core(a), _core(b)
    if len(ca) < 2 or len(cb) < 2:
        ca, cb = NAME_RE.sub('', (a or '')), NAME_RE.sub('', (b or ''))
    if len(ca) < 2 or len(cb) < 2:
        return False
    return ca in cb or cb in ca


def should_skip(link, company=''):
    d = load_ledger()
    nl = _norm(link)
    for e in d.get('entries', []):
        if e.get('status') not in ('applied', 'sent'):
            continue
        if nl and _norm(e.get('link')) == nl:
            return True, '已投递（link %s）' % e.get('sent_at', '?')
        if company and _name_hit(company, e.get('company', '')):
            return True, '已投递（公司「%s」%s）' % (e.get('company', ''), e.get('sent_at', '?'))
    return False, ''


def record_sent(link, company, position, greeting, status='applied', note=''):
    d = load_ledger()
    d.setdefault('entries', []).append({
        'link': link, 'company': company, 'position': position,
        'greeting_len': len(greeting or ''),
        'greeting_head': (greeting or '')[:15],
        'status': status, 'sent_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'note': note})
    save_ledger(d)


RANGE_RE = re.compile(r'(20\d{2})[.\-/](\d{1,2})\s*[–\-—~至]\s*(20\d{2})[.\-/](\d{1,2})')


def validate_greeting(greeting, resume_text, facts_text='', jd_text=''):
    """返回 (ok, problems, warnings)。problems 阻断发送。"""
    problems, warnings = [], []
    g = (greeting or '').strip()
    if not g:
        return False, ['招呼语为空'], []

    # ① 客套词
    for b in BANNED_KESHI:
        if b in g:
            problems.append('客套词「%s」' % b)

    # ② 就业类型（用户明确要求剔除）
    for b in BANNED_EMPLOYMENT:
        if b in g:
            problems.append('就业类型「%s」——用户要求招呼语不写实习/全职/出勤' % b)

    # ③ 学校/专业（JD 里没提就禁止）
    jd = jd_text or ''
    for b in BANNED_SCHOOL:
        if b in g and b not in jd:
            problems.append('学校/专业「%s」与岗位无关，应删除' % b)

    # ④ 前 15 字身份标签
    head = g[:15]
    for b in BANNED_IDENTITY_HEAD:
        if b in head:
            problems.append('前15字含身份标签「%s」：%s' % (b, head))

    # ⑤ 反问
    if re.search(r'(请问|想请教|不知.{0,6}(怎么|如何|是否)|你们.{0,10}(怎么|如何))', g):
        problems.append('反问/请教句式')

    # ⑥ 数字真实性
    src = (resume_text or '') + '\n' + (facts_text or '')
    src_nums = set(re.findall(r'\d+(?:\.\d+)?', src))
    src_flat = src.replace(',', '').replace('，', '')
    SAFE = {'15','20','100','3','5','6','7','8','9','12','24','30','60','1','2','4','10',
            '2027','2026','2025','2024'}
    for n in set(re.findall(r'\d+(?:\.\d+)?', g)):
        if n in src_nums or n in src_flat or n in SAFE:
            continue
        problems.append('数字「%s」简历中无出处' % n)

    if len(g) > 300:
        warnings.append('字数 %d > 300' % len(g))
    if len(g) < 50:
        warnings.append('字数 %d 偏短' % len(g))

    return (len(problems) == 0), problems, warnings


def fix_greeting(greeting):
    """剥掉客套词、就业类型、学校专业。"""
    g = (greeting or '').strip()
    for b in BANNED_KESHI + BANNED_EMPLOYMENT + BANNED_SCHOOL:
        g = g.replace(b, '')
    # 清理残留的标点与空格
    g = re.sub(r'^[，,。.、：:\s|｜]+', '', g)
    g = re.sub(r'[，,]{2,}', '，', g)
    g = re.sub(r'\s{2,}', ' ', g)
    return g.strip()
