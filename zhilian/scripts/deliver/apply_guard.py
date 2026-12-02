"""投递前守卫：跨运行去重、内容真实性和招呼语清理。"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tempfile
import time
from contextlib import contextmanager
import uuid

import paths
from deliver.greeting_text import candidate_text
from zhilian.parsers import normalize_link, safe_job_link

# 保留源守卫的词表及阈值，并补全平台无关的禁用表达。
BANNED_KESHI = ['您好', '你好', '虽然我没有经验', '我对贵司', '还招人吗',
                '想请教', '想问问', '请问', '尊敬的HR', '尊敬的hr', '贵公司', '期待您的回复']
BANNED_EMPLOYMENT = ['可实习', '兼职', '全职到岗', '每周到岗', '每周出勤',
                     '每周4天', '每周3天', '每周5天', '周4天', '周3天', '周5天',
                     '实习时长', '可实习时长', '实习', '全职', '出勤', '坐班']
BANNED_IDENTITY_HEAD = ['2027届', '2027 届', '本科', '硕士', '应届生', '在校生', '硕士研究生']
# 「给排水」「土木工程」本身是岗位领域常用词，只有后面跟「专业」才算身份标签；
# 专业名由 SCHOOL_RE 的「…专业」分支捕获。
BANNED_SCHOOL = ['南华大学', '南华', '土木水利', '给排水专业', '土木工程专业']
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
BLOCKING_STATUSES = {'applied', 'sent', 'unverified', 'pending', 'blocked'}


class LedgerCorrupt(RuntimeError):
    """台账 JSON 损坏或结构非法；调用方必须报错退出，不能覆盖原文件。"""


class LedgerLockTimeout(RuntimeError):
    """同一台账被其它进程占用超时。"""


LOCK_TIMEOUT = 10


@contextmanager
def ledger_lock(timeout=LOCK_TIMEOUT):
    """跨进程互斥：POSIX 用 fcntl.flock，Windows 用 msvcrt.locking。"""
    target = Path(paths.sent_ledger_path())
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_path = target.with_name(target.name + '.lock')
    stream = open(lock_path, 'a+', encoding='utf-8')
    stream.write('\0')
    stream.flush()
    stream.seek(0)
    deadline = time.time() + timeout
    try:
        if os.name == 'nt':
            import msvcrt
            while True:
                try:
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.time() > deadline:
                        raise LedgerLockTimeout(f'台账被其它进程占用超过 {timeout}s：{lock_path}')
                    time.sleep(0.05)
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            while True:
                try:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.time() > deadline:
                        raise LedgerLockTimeout(f'台账被其它进程占用超过 {timeout}s：{lock_path}')
                    time.sleep(0.05)
            try:
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
    finally:
        stream.close()


def load_ledger(strict=False):
    """读取台账。

    strict=False（默认）：坏文件按空台账读取，供只读展示；
    strict=True：坏文件抛 LedgerCorrupt，写路径与投递判定必须用它。
    """
    target = Path(paths.sent_ledger_path())
    if not target.is_file():
        return {'version': 1, 'entries': []}
    try:
        data = json.loads(target.read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeError) as exc:
        if strict:
            raise LedgerCorrupt(f'台账不可解析：{target}（{exc}）；请先人工修复或备份后移走') from exc
        return {'version': 1, 'entries': []}
    if not isinstance(data, dict) or not isinstance(data.get('entries'), list):
        if strict:
            raise LedgerCorrupt(f'台账结构非法（entries 必须是数组）：{target}')
        return {'version': 1, 'entries': []}
    if strict and any(not isinstance(entry, dict) for entry in data['entries']):
        raise LedgerCorrupt(f'台账明细必须是对象：{target}')
    data['entries'] = [e for e in data['entries'] if isinstance(e, dict)]
    return data


def save_ledger(data):
    """同目录临时文件 + 原子替换，避免中断留下半份 JSON。调用方需已持锁。"""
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


def _dedupe_key(company, position=''):
    return _core(company) + '|' + _core(position)


def _job_link_key(link):
    safe = safe_job_link(str(link or ''))
    if safe:
        return safe.rsplit('/', 1)[-1].rsplit('.', 1)[0].casefold()
    return _norm(link)


def _skip_reason(entries, link, company, position) -> str:
    normalized = _job_link_key(link)
    for entry in entries:
        if entry.get('status') not in BLOCKING_STATUSES:
            continue
        if entry.get('status') == 'pending':
            label = '上次操作中断（pending），需人工核对'
        elif entry.get('status') in ('blocked', 'unverified'):
            label = '曾操作但未确认，需人工核对'
        else:
            label = '已投递'
        if normalized and _job_link_key(entry.get('link')) == normalized:
            return f'{label}（link {entry.get("sent_at", "?")}）'
        if not company:
            continue
        entry_position = str(entry.get('position') or '').strip()
        # 新台账按「公司+岗位」稳定键；旧条目没有岗位时退化为公司名近似匹配。
        if position and entry_position:
            if _dedupe_key(company, position) == _dedupe_key(entry.get('company'), entry_position):
                return f'{label}（公司+岗位「{entry.get("company", "")}/{entry_position}」）'
        elif _name_hit(company, entry.get('company', '')):
            return f'{label}（公司「{entry.get("company", "")}」）'
    return ''


def should_skip(link, company='', position='') -> tuple[bool, str]:
    with ledger_lock():
        reason = _skip_reason(load_ledger(strict=True)['entries'], link, company, position)
    return bool(reason), reason


def _mutate_ledger(mutate):
    with ledger_lock():
        data = load_ledger(strict=True)
        mutate(data)
        save_ledger(data)
        return data


def record_pending(link, company, position, greeting) -> str | None:
    """持锁检查并登记。并发或已有投递时返回 None。"""
    with ledger_lock():
        data = load_ledger(strict=True)
        if _skip_reason(data['entries'], link, company, position):
            return None
        entry_id = uuid.uuid4().hex
        data['entries'].append({
            'id': entry_id, 'link': _norm(link), 'company': company, 'position': position,
            'greeting_len': len(greeting or ''), 'greeting_head': (greeting or '')[:15],
            'status': 'pending', 'sent_at': time.strftime('%Y-%m-%d %H:%M:%S'), 'note': '动作前预写',
        })
        save_ledger(data)
    return entry_id


def record_result(entry_id, link, company, position, greeting, status, note=''):
    """把 pending 条目落为最终状态；找不到 pending（例如旧调用）则追加一条。"""
    def mutate(data):
        for entry in data['entries']:
            if entry_id is not None and entry.get('id') == entry_id:
                entry.update({'status': status, 'sent_at': time.strftime('%Y-%m-%d %H:%M:%S'), 'note': note})
                return
        data['entries'].append({
            'id': entry_id, 'link': _norm(link), 'company': company, 'position': position,
            'greeting_len': len(greeting or ''), 'greeting_head': (greeting or '')[:15],
            'status': status, 'sent_at': time.strftime('%Y-%m-%d %H:%M:%S'), 'note': note,
        })
    _mutate_ledger(mutate)


def record_sent(link, company, position, greeting, status='applied', note=''):
    record_result(None, link, company, position, greeting, status, note)


def _number_tokens(value):
    """把数字切成带单位的 token：25% / 5% / 800 / 3200，不做子串匹配。"""
    text = str(value or '').replace(',', '').replace('，', '')
    return [token.replace(' ', '') for token in NUMBER_UNIT_RE.findall(text)]


NUMBER_UNIT_RE = re.compile(r'\d+(?:\.\d+)?\s*%?')


def validate_greeting(greeting, resume_text='', facts_text='', jd_text='', *, job=None) -> tuple[bool, list, list]:
    text = str(greeting or '').strip()
    length = len(text)
    if job:
        text = candidate_text(text, job).strip()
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
    evidence = set(_number_tokens(source))
    for number in sorted(set(_number_tokens(text))):
        if number not in evidence:
            errors.append(f'数字「{number}」简历中无出处')
    if length > LONG_WARNING_LENGTH:
        warnings.append(f'字数 {length} > {LONG_WARNING_LENGTH}')
    if length < SHORT_WARNING_LENGTH:
        warnings.append(f'字数 {length} 偏短')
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
