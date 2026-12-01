"""岗位需求抽取：规则优先，LLM 只在规则抽不出关键项时兜底。

对外只暴露
`extract_requirements(detail_jd, profile=None, *, job=None, run_dir=None) -> dict`；
传入平台结构化 `job`（CSV 行）时，学历/经验/薪资以字段值为准，JD 只提供技能与门槛。

设计原则（对应任务验收）：
1. 规则是可离线单测的主路径，覆盖绝大多数智联 JD 的固定写法
   （"本科及以上"、"3-5年"、"15-25K"、"1.5-2万"、"面议"、"需持证"…）。
2. 只有关键项缺失、且调用方显式给了 ``run_dir`` 时才调用 LLM；LLM 的任何失败
   都必须回退到规则结果，绝不向上抛异常（下游 CLI 不该因为一次模型抖动而崩）。
3. LLM 只能补齐规则没抽到的字段，不覆盖规则已经抽到的结果——规则抽到就是准的。
"""
from __future__ import annotations

import re
from typing import Any, Optional

# ---------------------------------------------------------------------------
# 学历
# ---------------------------------------------------------------------------

# 学历文本 → 等级序数。数值越大越高；0 表示"不限/无要求"（无门槛）。
# 顺序很重要：先匹配更高学历，`parse_degree_level` 用 min() 取最低可接受档，
# 因此「大专或本科」取 3（大专），「本科及以上」取 4（本科，不因"及以上"抬高）。
_DEGREE_LEVELS = [
    ('博士', 6), ('硕士', 5), ('研究生', 5),
    ('本科', 4), ('学士', 4),
    ('大专', 3), ('专科', 3),
    ('中专', 2), ('高中', 2),
    ('初中', 1),
]

# "不限"类文案 → 无门槛。
_DEGREE_UNLIMITED = ('不限', '无要求', '不要求', '学历不限', '不限学历')


def parse_degree_level(text: Any, default: int = 0) -> int:
    """学历文本 → 等级序数（博士6/硕士5/本科4/大专3/中专高中2/初中1）。

    - '不限' 及空值返回 0（无门槛）。
    - '本科及以上' 取'本科'的等级（"及以上"不抬高门槛）。
    - '大专或本科' 这类并列取最低档（最低能接受的学历才是门槛）。
    - 无法识别返回 ``default``。
    """
    if not text:
        return 0
    s = str(text).strip().lower()
    if not s:
        return 0
    if any(u in s for u in _DEGREE_UNLIMITED):
        return 0
    matched = [level for name, level in _DEGREE_LEVELS if name in s]
    if matched:
        return min(matched)
    return default


# ---------------------------------------------------------------------------
# 经验年限
# ---------------------------------------------------------------------------

# 无年限门槛的经验文案（命中即视为"经验不限"，gap=0）。
# 只保留明确的"不限"说法；'相关经验/有经验' 这类弱短语不再算不限，
# 否则 "3年以上相关经验" 会被误判成 0 年门槛。
_EXP_UNLIMITED = (
    '应届', '经验不限', '不限经验', '1年以内', '1年以下', '在校', '在校生',
    '无经验', '无需经验',
)
# 整个字段就等于这个值时视为不限（避免整段 JD 的 "学历不限" 被当初经验不限）。
_EXP_UNLIMITED_EXACT = ('不限', '经验不限', '不限经验', '应届', '应届生', '在校', '在校生')


def parse_exp_years(text: Any) -> Optional[float]:
    """经验文本 → 要求的最低年限（float）。无法判断返回 None。

    区间（"3-5年"）取**下限**：门槛是"至少 3 年"，用下限比较才不会把
    3 年经验的候选人误判为不达标。'应届/经验不限' 返回 0.0。
    """
    if not text:
        return None
    s = str(text).strip()
    if not s:
        return None
    if s in _EXP_UNLIMITED_EXACT:
        return 0.0
    if any(t in s for t in _EXP_UNLIMITED):
        return 0.0

    # JD 里常见 "2.3年以上水处理经验"，真实含义是列表序号 2 + 正文 "3年以上"。
    # 只剥离开头、且其正后方就是 "...年" 的序号，避免把 "1.5-2.5年" 剥成 "5-2.5年"。
    s = re.sub(r'(?m)^\s*\d{1,2}\s*[.、．)]\s*(?=\d+(?:\.\d+)?\s*年)', '', s)

    # "3-5年" / "3~5 年" / "1.5-2.5年" —— 取两端中的较小值。
    # 日期/年份区间（如“2024-2025年”）不是经验门槛，继续寻找后续候选。
    m = re.search(r'(\d+(?:\.\d+)?)\s*[-~～至]\s*(\d+(?:\.\d+)?)\s*年', s)
    if m:
        value = min(float(m.group(1)), float(m.group(2)))
        if max(float(m.group(1)), float(m.group(2))) <= 50:
            return value

    # 经验字段有时混入岗位编号/日期（如“2024年发布，要求3年以上”）。
    # 逐个候选寻找合理年限：跳过明显年份、岗位编号后的数字，并保留专用
    # 经验字段中的裸“8年”作为真实门槛。
    for m in re.finditer(r'(?<!\d)(\d+(?:\.\d+)?)\s*年', s):
        value = float(m.group(1))
        if value > 50:
            continue
        prefix = s[:m.start()]
        if any(marker in prefix[-8:] for marker in ('编号', '发布', '年份')):
            continue
        return value
    return None


# ---------------------------------------------------------------------------
# 薪资（统一折算为"月薪千元 K"区间）
# ---------------------------------------------------------------------------

_WORKDAYS_PER_MONTH = 21.75
# 单位 → 千元倍率
_SALARY_UNITS = {'万': 10.0, '千': 1.0, 'k': 1.0, '元': 0.001, None: 1.0}


def parse_salary(text: Any) -> tuple[int, int]:
    """薪资文本 → (min_k, max_k)，单位"月薪千元"；无法解析 / 面议返回 (0, 0)。

    支持：'15-25K'、'20K'、'1-2万'、'1.5万'、'8千-1.2万'、'200-300元/天'、
    '年薪20-30万'、'15-25K·13薪'、'面议'。
    """
    if not text:
        return 0, 0
    s = str(text).lower().replace('ｋ', 'k')
    if '面议' in s or '面谈' in s:
        return 0, 0
    # 去掉 '·13薪' 这类年终倍数后缀，避免把 13 当成薪资数值
    s = re.sub(r'[·•․,，、\s]*\d+\s*薪', '', s)

    # 计薪周期只看金额前缀；JD 附带“工作经验3年”时不可误作年薪。
    if re.search(r'年薪', s):
        months = 12.0
    elif '日薪' in s or '元/天' in s or '元/日' in s:
        months = 1 / _WORKDAYS_PER_MONTH
    elif '时薪' in s or '元/时' in s or '元/小时' in s:
        months = 1 / (_WORKDAYS_PER_MONTH * 8)
    else:
        months = 1.0

    pairs: list[tuple[float, Optional[str]]] = []
    for part in re.split(r'[-~～至]', s, maxsplit=1):
        m = re.search(r'(\d+(?:\.\d+)?)\s*(万|千|k|元)?', part)
        if m:
            pairs.append((float(m.group(1)), m.group(2)))
    if not pairs:
        return 0, 0

    # 年薪范围通常是“20-30万”；分母按区间单位判断，避免“20-30万/年”
    # 及 JD 里的“工作经验3年”触发错误年化。
    annual = '年薪' in s or ('年' in s and any(unit == '万' for _, unit in pairs))
    if annual:
        months = 12.0
    # 缺省单位时沿用另一端的单位（'15-25K' 左端无单位；'8千-1.2万' 两端不同）
    fallback = next((u for _, u in pairs if u), None)
    values = [v * _SALARY_UNITS[u or fallback] / months for v, u in pairs]

    low = round(min(values))
    high = round(max(values))
    if high <= 0 or high > 1000:   # 越界基本是单位判断错了，按解析失败处理
        return 0, 0
    return max(low, 1), high


# 薪资片段定位：JD 是一大段文本，直接把整段丢给 parse_salary 会被"3-5年"里的
# 数字和"年"字带偏（被当成年薪、把 3/5 当金额）。先在原文里切出带单位的金额片段，
# 再交给 parse_salary，抽取才稳。
_SALARY_UNIT = r'(?:k|K|ｋ|千|万|元)'
_SALARY_CORE = rf'\d+(?:\.\d+)?\s*(?:[-~～至]\s*\d+(?:\.\d+)?)?\s*{_SALARY_UNIT}'
_SALARY_RE = re.compile(r'(年薪|月薪|日薪|时薪)?\s*(' + _SALARY_CORE + r')(?:\s*[·•]\s*\d+\s*薪)?')


def _locate_salary_text(text: str) -> str:
    """从 JD 原文中切出"带金额单位"的片段（含可选的月薪/年薪前缀）。

    找不到带单位的金额就返回空串，交给调用方决定（可能是"面议"或根本没写）。
    """
    if not text:
        return ''
    m = _SALARY_RE.search(text)
    if not m:
        return ''
    return (m.group(1) or '') + m.group(2)


# ---------------------------------------------------------------------------
# 技能词表
# ---------------------------------------------------------------------------

# 常见技术词表：命中小写匹配，展示名保留可读写法。覆盖后端/前端/数据/测试/移动端。
_TECH_DISPLAY = {
    'python': 'Python', 'java': 'Java', 'golang': 'Golang', 'go': 'Go',
    'node.js': 'Node.js', 'nodejs': 'Node.js', 'javascript': 'JavaScript',
    'typescript': 'TypeScript', 'c++': 'C++', 'c#': 'C#', 'php': 'PHP',
    'ruby': 'Ruby', 'rust': 'Rust', 'scala': 'Scala', 'kotlin': 'Kotlin',
    'swift': 'Swift', 'sql': 'SQL', 'mysql': 'MySQL', 'postgresql': 'PostgreSQL',
    'redis': 'Redis', 'mongodb': 'MongoDB', 'elasticsearch': 'Elasticsearch',
    'kafka': 'Kafka', 'rabbitmq': 'RabbitMQ', 'django': 'Django', 'flask': 'Flask',
    'fastapi': 'FastAPI', 'spring': 'Spring', 'spring boot': 'Spring Boot',
    'springboot': 'Spring Boot', 'mybatis': 'MyBatis', 'hibernate': 'Hibernate',
    'vue': 'Vue', 'react': 'React', 'angular': 'Angular', 'html': 'HTML',
    'css': 'CSS', 'jquery': 'jQuery', 'bootstrap': 'Bootstrap', 'linux': 'Linux',
    'docker': 'Docker', 'kubernetes': 'Kubernetes', 'k8s': 'K8s', 'git': 'Git',
    'jenkins': 'Jenkins', 'nginx': 'Nginx', 'hadoop': 'Hadoop', 'spark': 'Spark',
    'flink': 'Flink', 'hive': 'Hive', 'etl': 'ETL', 'pytorch': 'PyTorch',
    'tensorflow': 'TensorFlow', 'nlp': 'NLP', 'llm': 'LLM', 'rag': 'RAG',
    'agent': 'Agent', 'uniapp': 'uni-app', 'android': 'Android', 'ios': 'iOS',
    'flutter': 'Flutter', 'dart': 'Dart', 'unity': 'Unity', 'cocos': 'Cocos',
    'excel': 'Excel', 'tableau': 'Tableau', 'power bi': 'Power BI',
    'selenium': 'Selenium', 'pytest': 'pytest', '机器学习': '机器学习',
    '深度学习': '深度学习', '大模型': '大模型', '数据分析': '数据分析',
    '数据挖掘': '数据挖掘', '自动化测试': '自动化测试', '小程序': '小程序',
}

# 判断 ASCII 技能词出现时是否需要词边界，避免 'go' 命中 'algorithm'/'谷歌'。
_ASCII_SKILL = re.compile(r'^[a-z0-9+#. ]+$')


def _skill_in_text(skill: str, text: str) -> bool:
    """技能词是否出现在（已小写的）文本中。ASCII 词加边界防误命中。"""
    if not skill:
        return False
    key = skill.lower().strip()
    if not key:
        return False
    if _ASCII_SKILL.match(key):
        return re.search(r'(?<![a-z0-9])' + re.escape(key) + r'(?![a-z0-9])', text) is not None
    return key in text


def _extract_skills(text: str, profile: Optional[dict]) -> list[str]:
    """从 JD 文本抽技能：技术词表命中 ∪ 简历技能在 JD 中出现者。"""
    found: list[str] = []
    seen: set[str] = set()
    for key, display in _TECH_DISPLAY.items():
        if _skill_in_text(key, text) and key not in seen:
            seen.add(key)
            found.append(display)
    for raw in (profile or {}).get('skills', []) or []:
        key = str(raw).strip()
        if not key:
            continue
        low = key.lower()
        if low in seen:
            continue
        # 简历技能可能不在词表里（如自造框架名），只要 JD 提到就收
        if _skill_in_text(low, text):
            seen.add(low)
            found.append(key)
    return found


# ---------------------------------------------------------------------------
# 硬门槛
# ---------------------------------------------------------------------------

# 标签 → 正则。命中即登记到 gates，由 scoring 评估是否阻断投递。
_GATE_PATTERNS = [
    ('需持证', re.compile(r'持证|持有.{0,8}证书|需.{0,4}证|资格证|执业证')),
    ('需出差', re.compile(r'需?要?出差|可接受出差|出差')),
    ('不接受应届', re.compile(r'不?接受?应届|不招应届|应届勿扰|非应届')),
    ('需相关专业', re.compile(r'相关专业|专业对口')),
]


def _extract_gates(text: str) -> list[str]:
    gates: list[str] = []
    for label, pattern in _GATE_PATTERNS:
        if pattern.search(text):
            gates.append(label)
    return gates


# ---------------------------------------------------------------------------
# LLM 兜底
# ---------------------------------------------------------------------------

_LLM_PROMPT = """你是招聘 JD 结构化抽取器。只根据给出的 JD 文本抽取字段，信息缺失就留空，不要臆测。
只输出一个 JSON 对象，字段如下：
{"degree_level": 0, "exp_years": 0, "salary_min": 0, "salary_max": 0, "skills": [], "gates": []}
说明：degree_level 用数字（0=不限,1=初中,2=中专/高中,3=大专,4=本科,5=硕士,6=博士）；
exp_years 为要求的最低年限（年，数字）；salary_min/salary_max 为月薪千元(K)，无法判断填 0；
skills 为 JD 要求的技能字符串数组；gates 为硬门槛短语数组（如需持证/需出差/不接受应届）。

JD：
{jd}
"""


def _llm_fill_missing(text: str, rule: dict, *, run_dir: Optional[str]) -> Optional[dict]:
    """规则抽不全时调 LLM 补齐缺失字段；任何异常返回 None（调用方保留规则结果）。"""
    try:
        from llm.client import chat_json  # 延迟导入：纯规则路径与单测不需要它
    except Exception:
        return None
    try:
        prompt = _LLM_PROMPT.replace('{jd}', text[:4000])
        data = chat_json(prompt, stage='requirements', run_dir=run_dir)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def _empty_result(text: str = '') -> dict:
    return {
        'degree_level': 0,
        'exp_years': None,
        'salary_min': 0,
        'salary_max': 0,
        'skills': [],
        'gates': [],
        'raw': {'text_len': len(text or ''), 'source': 'empty'},
    }


def extract_requirements(detail_jd: Any, profile: Optional[dict] = None,
                         *, job: Optional[dict] = None,
                         run_dir: Optional[str] = None) -> dict:
    """从岗位详情 JD 抽取结构化要求。

    给了 ``job``（CSV 行）时，学历/经验/薪资优先取平台结构化字段，
    JD 正文只用于技能与门槛短语：正文里混着 "1. 负责…" 这样的列表序号、
    "8.30-20.30" 的作息时间和 "2.3年以上" 这类粘连写法，纯文本解析必然更脏。

    返回::

        {
          "degree_level": int,      # 0=不限 1=初中 … 6=博士
          "exp_years": float|None,  # 要求最低年限；None=无法判断
          "salary_min": int,        # 月薪千元(K)，0=未知/面议
          "salary_max": int,
          "skills": [str, ...],
          "gates": [str, ...],      # 硬门槛短语
          "raw": {...}              # 抽取来源与命中细节，供排错
        }

    规则先抽；仅当关键项（学历/经验/薪资）缺失且给了 ``run_dir`` 时调 LLM 补齐，
    LLM 失败回退规则结果，绝不抛异常。
    """
    job = dict(job or {})
    text = str(detail_jd or '').strip()
    job_degree = str(job.get('degree') or '').strip()
    job_exp = str(job.get('experience') or '').strip()
    job_salary = str(job.get('salary') or '').strip()
    if not text and not (job_degree or job_exp or job_salary):
        return _empty_result(text)

    low = text.lower()

    # ---- 规则抽取：结构化字段优先，JD 文本兜底 ----
    degree_level = parse_degree_level(job_degree or text)
    degree_is_unlimited = any(u in (job_degree + text) for u in _DEGREE_UNLIMITED)
    exp_years = parse_exp_years(job_exp) if job_exp else parse_exp_years(text)
    if exp_years is None and job_exp:
        exp_years = parse_exp_years(text)
    if job_salary:
        salary_min, salary_max = parse_salary(job_salary)
    else:
        salary_min, salary_max = 0, 0
    # 结构化薪资是"面议/缺失"时，才允许用 JD 里带单位的金额片段补。
    if salary_max == 0 and text:
        salary_min, salary_max = parse_salary(_locate_salary_text(text))
    skills = _extract_skills(low, profile)
    gates = _extract_gates(text)

    result = {
        'degree_level': degree_level,
        'exp_years': exp_years,
        'salary_min': salary_min,
        'salary_max': salary_max,
        'skills': skills,
        'gates': gates,
        'raw': {
            'text_len': len(text),
            'source': 'job+rule' if job else 'rule',
            'degree_unlimited': degree_is_unlimited,
        },
    }

    # ---- 判断关键项是否缺失 ----
    # 学历缺失 = 既没识别出等级、JD 又没写"不限"；经验 None；薪资 (0,0)。
    degree_missing = degree_level == 0 and not degree_is_unlimited
    exp_missing = exp_years is None
    salary_missing = salary_max == 0
    missing = degree_missing or exp_missing or salary_missing

    # 只有同时缺到"值得兜底"的程度才发请求：至少有一项关键项缺失且给了 run_dir。
    if missing and run_dir:
        data = _llm_fill_missing(text, result, run_dir=run_dir)
        if data is None:
            result['raw']['llm_fallback'] = 'failed'
        else:
            # 只补缺失字段，规则已抽到的不覆盖
            if degree_missing:
                try:
                    lvl = int(data.get('degree_level') or 0)
                    if 0 <= lvl <= 6:
                        result['degree_level'] = lvl
                except (TypeError, ValueError):
                    pass
            if exp_missing:
                try:
                    val = data.get('exp_years')
                    if val is not None:
                        result['exp_years'] = float(val)
                except (TypeError, ValueError):
                    pass
            if salary_missing:
                try:
                    smin = int(data.get('salary_min') or 0)
                    smax = int(data.get('salary_max') or 0)
                    if smax > 0 and 0 < smin <= smax <= 1000:
                        result['salary_min'], result['salary_max'] = smin, smax
                except (TypeError, ValueError):
                    pass
            if not result['skills'] and isinstance(data.get('skills'), list):
                result['skills'] = [str(s).strip() for s in data['skills'] if str(s).strip()]
            if not result['gates'] and isinstance(data.get('gates'), list):
                result['gates'] = [str(g).strip() for g in data['gates'] if str(g).strip()]
            result['raw']['source'] = 'rule+llm'

    return result
