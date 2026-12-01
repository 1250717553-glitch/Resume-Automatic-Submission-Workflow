"""投递前守卫：跨运行去重、内容真实性和招呼语清理。"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tempfile
import time

import paths
from zhilian.parsers import normalize_link

# 保留源守卫的词表及阈值，并补全平台无关的禁用表达。
BANNED_KESHI = ['您好', '你好', '虽然我没有经验', '我对贵司', '还招人吗',
                '想请教', '想问问', '请问', '尊敬的HR', '尊敬的hr', '贵公司', '期待您的回复']
BANNED_EMPLOYMENT = ['可实习', '兼职', '全职到岗', '每周到岗', '每周出勤',
                     '每周4天', '每周3天', '每周5天', '周4天', '周3天', '周5天',
                     '实习时长', '可实习时长', '实习', '全职', '出勤', '坐班']
BANNED_IDENTITY_HEAD = ['2027届', '2027 届', '本科', '硕士', '应届生', '在校生', '硕士研究生']
BANNED_SCHOOL = ['南华大学', '南华', '土木水利', '给排水']
IDENTITY_HEAD_LENGTH = 15
SHORT_WARNING_LENGTH = 50
LONG_WARNING_LENGTH = 300
FIX_MIN_LENGTH = 80
FIX_MAX_LENGTH = 120
# 源文件有这些数字白名单；保留常量便于审计，但不再把白名单当作真实性证据。
SAFE = {'15', '20', '100', '3', '5', '6', '7', '8', '9', '12', '24', '30', '60',
        '1', '2', '4', '10', '2027', '2026', '2025', '2024'}
RANGE_RE = re.compile(r'(20\d{2})[.\-/](\d{1,2})\s*[–\-—~至]\s*(20\d{2})[.\-/](\d{1,2})')
SUFFIX_RE = re.compile(r'(有限责任公司|股份有限公司|有限公司|公司|股份|科技|集团|网络|信息|数据|智能|技术|传媒|教育|医疗|健康|银行|证券|资本|软件|电子|互联|产品经理|HRBP|hr|招聘|人事|经理|总监|总经理|专员|先生|女士)$', re.I)
NAME_RE = re.compile(r'[\u4e00-\u9fff]{1,3}(?:先生|女士)')
NUMBER_RE = re.compile(r'\d+(?:\.\d+)?')
QUESTION_RE = re.compile(r'(请问|想请教|想问问|不知.{0,6}(怎么|如何|是否)|你们.{0,10}(怎么|如何)|是否|吗[？?]|[？?])')
SCHOOL_RE = re.compile(r'[\u4e00-\u9fff]{2,15}(?:大学|学院)|[\u4e00-\u9fff]{2,12}专业')
IDENTITY_RE = re.compile(r'^(?:我是|我是一名|本人是|本人)[^，,。；;\n]{0,60}(?:大学|学院|专业|应届生|在校生|研究生)[^，,。；;\n]*[，,。；;\n]?')
BLOCKING_STATUSES = {'applied', 'sent', 'unverified'}


def load_ledger():
    """坏文件或错误结构按空台账读取，不因历史数据损坏崩溃。"""
    try:
        data = json.loads(Path(paths.sent_ledger_path()).read_text(encoding='utf-8'))
        if isinstance(data, dict) and isinstance(data.get('entries'), list):
            data['entries'] = [e for e in data['entries'] if isinstance(e, dict)]
            return data
    except (OSError, ValueError, UnicodeError):
        pass
    return {'version': 1, 'entries': []}


def save_ledger(data):
    """同目录临时文件 + 原子替换，避免中断留下半份 JSON。"""
    target = Path(paths.sent_ledger_path())
    target.parent.mkdir(parents=True, exist_ok=True)
    data['stats'] = {'total': len(data.get('entries', [])), 'last_run': time.strftime('%Y-%m-%d %H:%M:%S')}
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=target.parent,
                                         prefix=target.name + '.', suffix='.tmp', delete=False) as stream:
            name = stream.name
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, target)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)


def _norm(link):
    return normalize_link(str(link or '').split('?', 1)[0].split('#', 1)[0])


def _core(name):
    value = re.sub(r'\s+|[()（）]', '', str(name or '')).casefold()
    # HR 姓名只从开头剥除，避免误删公司主体。
    value = re.sub(r'^[\u4e00-\u9fff]{1,3}(?:先生|女士)', '', value)
    while True:
        updated = SUFFIX_RE.sub('', value)
        if updated == value:
            return value
        value = updated


def _name_hit(a, b):
    ca, cb = _core(a), _core(b)
    return len(ca) >= 2 and len(cb) >= 2 and (ca in cb or cb in ca)


def should_skip(link, company='') -> tuple[bool, str]:
    normalized = _norm(link)
    for entry in load_ledger()['entries']:
        if entry.get('status') not in BLOCKING_STATUSES:
            continue
        label = '曾操作但未确认，需人工核对' if entry.get('status') == 'unverified' else '已投递'
        if normalized and _norm(entry.get('link')) == normalized:
            return True, f'{label}（link {entry.get("sent_at", "?")}）'
        if company and _name_hit(company, entry.get('company', '')):
            return True, f'{label}（公司「{entry.get("company", "")}」）'
    return False, ''


def record_sent(link, company, position, greeting, status='applied', note=''):
    data = load_ledger()
    data['entries'].append({'link': _norm(link), 'company': company, 'position': position,
                            'greeting_len': len(greeting or ''), 'greeting_head': (greeting or '')[:15],
                            'status': status, 'sent_at': time.strftime('%Y-%m-%d %H:%M:%S'), 'note': note})
    save_ledger(data)


def validate_greeting(greeting, resume_text='', facts_text='', jd_text='') -> tuple[bool, list, list]:
    text = str(greeting or '').strip()
    errors, warnings = [], []
    if not text:
        return False, ['招呼语为空'], []
    # 客套语浪费 HR 列表前十五字，掩盖具体能力与岗位匹配。
    for word in BANNED_KESHI:
        if word in text:
            errors.append(f'客套词「{word}」')
    # 就业类型和出勤承诺容易替用户擅自作承诺，不能自动发送。
    for word in BANNED_EMPLOYMENT:
        if word in text:
            errors.append(f'就业类型「{word}」')
    # JD 未要求的学校专业与当前岗位无关，避免用身份替代能力证据。
    schools = set(BANNED_SCHOOL) | set(SCHOOL_RE.findall(text))
    for word in sorted(schools):
        if word in text and word not in (jd_text or ''):
            errors.append(f'学校/专业「{word}」与岗位无关，应删除')
    # 开头身份标签占掉最有价值的预览位置。
    head = text[:IDENTITY_HEAD_LENGTH]
    if any(word in head for word in BANNED_IDENTITY_HEAD) or IDENTITY_RE.match(text):
        errors.append(f'前15字含身份标签：{head}')
    # 反问与请教不能说明能解决什么问题，且可能形成无意义的自动对话。
    if QUESTION_RE.search(text):
        errors.append('反问/请教句式')
    # 数字必须能在简历或事实材料找到完整数值，不能靠常见数字白名单放行。
    source = (resume_text or '') + '\n' + (facts_text or '')
    evidence = set(NUMBER_RE.findall(source.replace(',', '').replace('，', '')))
    for number in sorted(set(NUMBER_RE.findall(text.replace(',', '').replace('，', '')))):
        if number not in evidence:
            errors.append(f'数字「{number}」简历中无出处')
    if len(text) > LONG_WARNING_LENGTH:
        warnings.append(f'字数 {len(text)} > {LONG_WARNING_LENGTH}')
    if len(text) < SHORT_WARNING_LENGTH:
        warnings.append(f'字数 {len(text)} 偏短')
    return not errors, errors, warnings


def fix_greeting(greeting: str) -> str:
    """删去冗余句并压到 80–120 字；不足 80 字保留原事实，不凭空补写。"""
    text = str(greeting or '').strip()
    # 先剥客套开头再匹配身份句，保证一次清理就收敛。
    for word in sorted(BANNED_KESHI, key=len, reverse=True):
        text = re.sub(r'^' + re.escape(word) + r'[，,。！!：:\s]*', '', text)
    text = IDENTITY_RE.sub('', text)
    # 整句删除疑问，避免删除问号后把反问伪装为事实。
    sentences = re.findall(r'[^。！？!?\n]+[。！？!?]?|\n', text)
    text = ''.join(s for s in sentences if not QUESTION_RE.search(s))
    for word in sorted(BANNED_KESHI + BANNED_EMPLOYMENT + BANNED_SCHOOL, key=len, reverse=True):
        text = text.replace(word, '')
    text = re.sub(r'^[，,。.、：:\s|｜]+', '', text)
    text = re.sub(r'[，,]{2,}', '，', text)
    text = re.sub(r'\s+', ' ', text).strip()
    if len(text) > FIX_MAX_LENGTH:
        shortened = text[:FIX_MAX_LENGTH]
        boundary = max(shortened.rfind(mark) for mark in '。；;，,')
        text = shortened[:boundary + 1] if boundary >= FIX_MIN_LENGTH - 1 else shortened
    return text.strip()
