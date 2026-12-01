"""6 维加权规则评分与投递分类（智联版，可维护实现）。

对外签名（INTERFACES 第 13 节）::

    score_job(job: dict, profile: dict, requirements: dict | None = None) -> dict
        # 返回 job 副本 + {"score", "category", "reasons", "gaps"}
    classify(score: int, category: str) -> str   # "tier1".."tier4"

评分维度与权重全部集中在下方常量，并逐条写明"为什么这样分"。调整阈值只需改常量。
是否投递由 ``category`` 独立裁定（硬门槛优先，不受总分影响），与源仓库设计一致：
"匹配度分数"（排序用）和"能不能投"（决策用）是两个正交维度，混在一起会让分数失去含义。
"""
from __future__ import annotations

import re
from typing import Any, Optional

from matcher.requirements import parse_degree_level, parse_exp_years, parse_salary

# ==================== 权重（满分 100） ====================
# 权重设计的核心：**技能命中率最高**。人岗匹配最直接的信号就是"JD 要的技能候选人会不会"，
# 所以给它接近一半的权重；学历/经验/薪资是门槛性质的"必要条件"，达标即给分、不达标在
# category 里单独处理，因此权重次之且数值接近；HR 活跃度与地点只做微调。
W_SKILL = 40       # 技能命中率：最直接、最可量化的匹配信号，权重最高
W_DEGREE = 15      # 学历达标：门槛项，达标给满，不达标在 category 判 cannot_apply
W_EXPERIENCE = 15  # 经验年限：另一个门槛项，差距越大扣得越多
W_SALARY = 15      # 薪资匹配：期望区间与 JD 区间是否重叠
W_HR_ACTIVITY = 8  # HR 活跃度：只反映"会不会回"，与匹配度正交，故低权重
W_LOCATION = 7     # 地点匹配：低权重，跨城通勤成本是软约束不是硬门槛

TOTAL_WEIGHT = W_SKILL + W_DEGREE + W_EXPERIENCE + W_SALARY + W_HR_ACTIVITY + W_LOCATION

# ==================== 分类阈值 ====================

# 进入 qualified 所需的最少技能命中数。智联岗位技能标签普遍比 BOSS 少，
# 取 3 而不是 4：2 项以下太容易靠"Python 会一点"误判可投。
QUALIFIED_MIN_SKILLS = 3

# 经验差 ≥ 此值（年）直接判不可投递：差 3 年不是"优化简历"能补的。
CANNOT_APPLY_EXP_GAP = 3.0
# 薪资期望差距 > 此值（K）直接判不可投递：差 8K 以上说明岗位不是为这个候选人准备的。
CANNOT_APPLY_SALARY_GAP = 8

# 技术栈锁死时给分数的上限。压在 75 以内：不达标就不该出现在高分榜，但仍高于
# 垫底分，便于在报告里看到"为什么不可投"而不是被直接丢掉。
STACK_MISMATCH_MAX = 75

# ==================== 分档阈值（INTERFACES 第 6 节） ====================
TIER1_MIN_SCORE = 80   # tier1 = qualified 且 score≥80（优先投递）
TIER2_MIN_SCORE = 60   # need_optimization 里 score≥60 归 tier2，否则 tier3（勉强）

# 简历学历缺失时的兜底等级：按本科(4)处理，避免把没有学历信息的简历一律判低。
DEFAULT_RESUME_DEGREE_LEVEL = 4

# ==================== 技术栈识别 ====================

# 核心编程语言集合（用于"技术栈锁死"判定）。只有明确是语言/框架时才参与，
# 避免把"Excel/沟通"这类通用词误当技术栈。
_LANGUAGES = {
    'python', 'java', 'golang', 'go', 'node.js', 'nodejs', 'javascript',
    'typescript', 'c++', 'c#', 'php', 'ruby', 'rust', 'scala', 'kotlin',
    'swift', 'dart', 'c',
}


def _norm(value: Any) -> str:
    """技能名归一：小写、去空白、常见别名折叠。"""
    s = str(value or '').strip().lower()
    s = s.replace(' ', '')
    aliases = {
        'node': 'nodejs', 'node.js': 'nodejs', 'nodejs': 'nodejs',
        'js': 'javascript', 'ts': 'typescript', 'py': 'python',
        'golang': 'go', 'k8s': 'kubernetes', 'springboot': 'springboot',
        'c#': 'c#', 'c++': 'c++',
    }
    return aliases.get(s, s)


def _profile_languages(profile: dict) -> set[str]:
    """从简历技能里识别候选人核心语言。空集表示"未声明技术栈"，跳过锁死判定。"""
    langs: set[str] = set()
    for raw in (profile or {}).get('skills', []) or []:
        n = _norm(raw)
        if n in _LANGUAGES:
            langs.add(n)
    return langs


def _job_languages(job: dict, requirements: Optional[dict]) -> set[str]:
    """从岗位技能标签 / JD 文本 / 抽取需求里识别岗位技术栈语言。"""
    found: set[str] = set()
    text_parts: list[str] = []
    skills_field = job.get('skills') or ''
    if isinstance(skills_field, (list, tuple)):
        text_parts.extend(str(s) for s in skills_field)
    else:
        text_parts.extend(str(skills_field).replace('|', '\n').split('\n'))
    text_parts.append(str(job.get('detail_jd') or ''))
    for s in (requirements or {}).get('skills', []) or []:
        text_parts.append(str(s))
    text = ' '.join(text_parts).lower()
    for lang in _LANGUAGES:
        # 'go' 需要词边界，否则会命中 'algorithm'/'google'
        if re.search(r'(?<![a-z0-9])' + re.escape(lang) + r'(?![a-z0-9])', text):
            found.add(lang)
    return found


# ==================== HR 活跃度 ====================

# 活跃度不进入"匹配度"分数，只作为一个小权重微调。判断"会不会回"与判断"是否匹配"
# 是两件事；但完全不计又浪费了爬取到的信号，所以给 8 分的小权重、缺数据时取中性。
_HR_NEUTRAL = 0.5


def _hr_factor(job: dict) -> float:
    """HR 活跃度文本 → 0~1 因子。无法识别/未采集返回中性 0.5。"""
    desc = str(job.get('hr_active') or '').strip()
    if not desc:
        return _HR_NEUTRAL
    if '在线' in desc:
        return 1.0
    m = re.search(r'(\d+)\s*[日天]', desc)
    if m:
        return max(0.3, 0.85 - int(m.group(1)) * 0.1)
    m = re.search(r'(\d+)\s*周', desc)
    if m:
        return max(0.2, 0.6 - int(m.group(1)) * 0.1)
    m = re.search(r'(\d+)\s*个?月', desc)
    if m:
        return max(0.1, 0.4 - int(m.group(1)) * 0.05)
    table = {'刚刚': 1.0, '今日': 0.9, '今天': 0.9, '本周': 0.6,
             '本月': 0.4, '半月': 0.5, '半个月': 0.5}
    for token, val in table.items():
        if token in desc:
            return val
    return _HR_NEUTRAL


# ==================== 地点 ====================

_PROVINCE_CITIES = {
    '江苏': ('南京', '苏州', '无锡', '常州', '镇江', '扬州', '泰州', '南通',
             '盐城', '淮安', '宿迁', '徐州', '连云港'),
}

# 县级市/区 → 所在地级市；智联的 city 字段有时直接给县级市名（张家港、昆山…），
# 只看 city 首字面量会把这类岗位误判为"地点不符"。
_COUNTY_TO_CITY = {
    '张家港': '苏州', '昆山': '苏州', '常熟': '苏州', '太仓': '苏州', '吴江': '苏州',
    '江阴': '无锡', '宜兴': '无锡', '溧阳': '常州', '丹阳': '镇江', '扬中': '镇江',
    '句容': '镇江', '靖江': '泰州', '泰兴': '泰州', '兴化': '泰州', '如皋': '南通',
    '海安': '南通', '启东': '南通', '海门': '南通', '东台': '盐城', '仪征': '扬州',
    '高邮': '扬州', '邳州': '徐州', '新沂': '徐州', '沭阳': '宿迁',
}


def _norm_area(text: str) -> str:
    """移除行政区后缀，保留县市原有的粒度。"""
    name = str(text or '').strip()
    for suffix in ('特别行政区', '自治区', '地区', '省', '市', '县', '区'):
        if name.endswith(suffix):
            name = name[:-len(suffix)]
    return name


def _location_factor(job: dict, profile: dict) -> tuple[float, str]:
    """地点匹配因子与理由。期望城市缺失时视为可接受（无法判断不误杀）。"""
    preference = str((profile or {}).get('expected_city') or '')
    expected_areas = [area for item in re.split(r'[,，、]', preference) if (area := _norm_area(item))]
    city = _norm_area(job.get('city') or '')
    district = _norm_area(job.get('district') or '')
    if not expected_areas or not (city or district):
        return 1.0, '地点未提供(视为可接受)'
    if '全国' in expected_areas:
        return 1.0, '地点不限(全国)'
    places = (city, district)
    parent_cities = {_COUNTY_TO_CITY.get(place) for place in places}
    label = job.get('city') or district
    for expected in expected_areas:
        if any(expected in place for place in places) or expected in parent_cities:
            return 1.0, f'地点匹配({label})'
        province_cities = _PROVINCE_CITIES.get(expected, ())
        if any(name in parent_cities or any(name in place for place in places)
               for name in province_cities):
            return 1.0, f'地点匹配({expected}省-{label})'
    return 0.0, f'地点不符(期望{"、".join(expected_areas)}, 岗位{label})'


# ==================== 主评分 ====================

def _job_required_skills(job: dict, requirements: Optional[dict]) -> list[str]:
    """岗位要求的技能列表：优先用 requirements 抽出的，再退回 CSV 的 skills 字段。"""
    if requirements and requirements.get('skills'):
        return [str(s).strip() for s in requirements['skills'] if str(s).strip()]
    raw = job.get('skills') or ''
    if isinstance(raw, (list, tuple)):
        items = [str(s) for s in raw]
    else:
        items = str(raw).replace('|', '|').split('|')
    return [s.strip() for s in items if str(s).strip()]


def score_job(job: dict, profile: dict, requirements: Optional[dict] = None) -> dict:
    """对单个岗位做 6 维加权评分与投递分类。

    返回 ``job`` 的副本，附加：
        score:int 0~100 / category: str / reasons: list[str] / gaps: list[str]
    """
    job = dict(job or {})
    profile = profile or {}
    reasons: list[str] = []
    gaps: list[str] = []

    # ---------- 1. 技能命中率（最高权重） ----------
    required = _job_required_skills(job, requirements)
    user_norms = {_norm(s) for s in (profile.get('skills') or []) if str(s).strip()}
    matched: list[str] = []
    missing: list[str] = []
    for skill in required:
        if _norm(skill) in user_norms:
            matched.append(skill)
        else:
            missing.append(skill)
    total_required = len(required)
    if total_required == 0:
        skill_rate = 1.0            # 岗位没写技能要求，不给惩罚
        reasons.append('岗位未列技能要求(技能项按满分)')
    else:
        skill_rate = len(matched) / total_required
        reasons.append(f'技能命中 {len(matched)}/{total_required} 项')
        if missing:
            gaps.append('缺少技能: ' + '、'.join(missing[:5]))
    skill_score = round(W_SKILL * skill_rate)

    # ---------- 2. 学历达标 ----------
    if requirements and 'degree_level' in requirements:
        jd_degree_level = int(requirements.get('degree_level') or 0)
    else:
        jd_degree_level = parse_degree_level(job.get('degree'))
    resume_level = parse_degree_level(profile.get('degree'), default=DEFAULT_RESUME_DEGREE_LEVEL)
    if resume_level == 0:
        resume_level = DEFAULT_RESUME_DEGREE_LEVEL
    degree_ok = jd_degree_level == 0 or resume_level >= jd_degree_level
    if jd_degree_level == 0:
        degree_score = W_DEGREE
        reasons.append('学历不限')
    elif degree_ok:
        degree_score = W_DEGREE
        reasons.append(f'学历达标(要求{_degree_name(jd_degree_level)}, 简历{_degree_name(resume_level)})')
    else:
        degree_score = 0
        gaps.append(f'学历不达标(要求{_degree_name(jd_degree_level)}, 简历{_degree_name(resume_level)})')

    # ---------- 3. 经验差距 ----------
    if requirements is not None and 'exp_years' in requirements:
        jd_exp = requirements.get('exp_years')
        jd_exp = None if jd_exp is None else float(jd_exp)
    else:
        jd_exp = None
    if jd_exp is None:
        jd_exp = parse_exp_years(job.get('experience'))
    raw_user_exp = profile.get('experience_years')
    if profile.get('experience_years_known') is False:
        raw_user_exp = None
    user_exp = float(raw_user_exp or 0)
    exp_gap: Optional[float]   # None = 无法判断
    exp_fully_met = False
    if jd_exp is None:
        experience_score = W_EXPERIENCE
        exp_gap = 0.0
        exp_fully_met = True
        reasons.append('经验要求无法判断(按满分)')
    elif jd_exp <= 0:
        experience_score = W_EXPERIENCE
        exp_gap = 0.0
        exp_fully_met = True
        reasons.append('经验不限/应届可投')
    elif raw_user_exp is None or raw_user_exp == '':
        experience_score = round(W_EXPERIENCE * 0.4)
        exp_gap = None
        reasons.append(f'要求经验{jd_exp:g}年(简历未填年限)')
        gaps.append('简历未填工作年限，无法确认经验')
    else:
        exp_gap = jd_exp - user_exp
        if exp_gap <= 0:
            experience_score = W_EXPERIENCE
            exp_fully_met = True
            reasons.append(f'经验符合(要求{jd_exp:g}年, 简历{user_exp:g}年)')
        elif exp_gap <= 1:
            experience_score = round(W_EXPERIENCE * 0.7)
            gaps.append(f'经验略差{exp_gap:g}年')
        elif exp_gap <= 2:
            experience_score = round(W_EXPERIENCE * 0.4)
            gaps.append(f'经验差{exp_gap:g}年')
        else:
            experience_score = round(W_EXPERIENCE * 0.1)
            gaps.append(f'经验差{exp_gap:g}年(较大)')

    # ---------- 4. 薪资差距 ----------
    if requirements and (requirements.get('salary_max') or 0) > 0:
        jd_sal_min = int(requirements['salary_min'])
        jd_sal_max = int(requirements['salary_max'])
    else:
        jd_sal_min, jd_sal_max = parse_salary(job.get('salary'))
    exp_min, exp_max = parse_salary(profile.get('expected_salary'))
    salary_known = jd_sal_max > 0
    salary_gap = 0
    if not salary_known:
        salary_score = round(W_SALARY * 0.5)   # 面议：中性，不奖不罚
        reasons.append('薪资面议/未知')
    elif exp_min == 0 and exp_max == 0:
        salary_score = W_SALARY                 # 候选人没写期望，无法判断 → 给满
        reasons.append('未填期望薪资(薪资项按满分)')
    elif jd_sal_min <= exp_max and jd_sal_max >= exp_min:
        salary_score = W_SALARY
        reasons.append(f'薪资匹配({jd_sal_min}-{jd_sal_max}K)')
    else:
        if jd_sal_max < exp_min:
            salary_gap = exp_min - jd_sal_max
            gaps.append(f'薪资低于期望{salary_gap}K({jd_sal_min}-{jd_sal_max}K)')
        else:
            salary_gap = jd_sal_min - exp_max
            gaps.append(f'薪资偏高于期望{salary_gap}K({jd_sal_min}-{jd_sal_max}K)')
        if salary_gap <= 3:
            salary_score = round(W_SALARY * 0.7)
        elif salary_gap <= CANNOT_APPLY_SALARY_GAP:
            salary_score = round(W_SALARY * 0.4)
        else:
            salary_score = round(W_SALARY * 0.1)

    # ---------- 5. 技术栈匹配（锁死判定） ----------
    core_langs = _profile_languages(profile)
    job_langs = _job_languages(job, requirements)
    stack_mismatch = bool(core_langs) and bool(job_langs) and job_langs.isdisjoint(core_langs)
    if core_langs and job_langs and not stack_mismatch:
        reasons.append('技术栈匹配')

    # ---------- 6. HR 活跃度 ----------
    hr_factor = _hr_factor(job)
    hr_score = round(W_HR_ACTIVITY * hr_factor)

    # ---------- 7. 地点 ----------
    loc_factor, loc_reason = _location_factor(job, profile)
    location_score = round(W_LOCATION * loc_factor)
    reasons.append(loc_reason)
    if loc_factor < 1.0:
        gaps.append(loc_reason)

    # ---------- 汇总 ----------
    score = skill_score + degree_score + experience_score + salary_score + hr_score + location_score
    score = max(0, min(100, score))

    # ---------- 投递分类（硬门槛优先，与总分解耦） ----------
    category, cat_reason = _decide_category(
        degree_ok=degree_ok,
        stack_mismatch=stack_mismatch,
        stack_reason=(f'技术栈锁死(核心{"/".join(sorted(core_langs))} vs 岗位{"/".join(sorted(job_langs))})'
                      if stack_mismatch else ''),
        exp_gap=exp_gap,
        salary_gap=salary_gap,
        salary_known=salary_known,
        matched_count=len(matched),
        exp_fully_met=exp_fully_met,
        gates=(requirements or {}).get('gates') or [],
        user_exp=user_exp,
        profile=profile,
    )
    reasons.append(cat_reason)

    # 技术栈锁死：分数封顶，确保不会因其他维度高分而看似可投
    if stack_mismatch:
        score = min(score, STACK_MISMATCH_MAX)
        if category != 'cannot_apply':
            category = 'cannot_apply'

    result = dict(job)
    result.update({
        'score': int(score),
        'category': category,
        'reasons': reasons,
        'gaps': gaps,
    })
    return result


def _degree_name(level: int) -> str:
    return {0: '不限', 1: '初中', 2: '中专/高中', 3: '大专', 4: '本科', 5: '硕士', 6: '博士'}.get(level, str(level))


def _decide_category(*, degree_ok: bool, stack_mismatch: bool, stack_reason: str,
                     exp_gap: Optional[float], salary_gap: int, salary_known: bool,
                     matched_count: int, exp_fully_met: bool, gates: list,
                     user_exp: float, profile: dict) -> tuple[str, str]:
    """裁定投递分类。三类互斥且穷尽：cannot_apply / qualified / need_optimization。

    硬门槛优先：命中任一硬门槛即 cannot_apply，不受总分影响。
    """
    # 硬门槛 1：学历不达标
    if not degree_ok:
        return 'cannot_apply', '学历硬性不达标'
    # 硬门槛 2：技术栈锁死
    if stack_mismatch:
        return 'cannot_apply', stack_reason or '技术栈不匹配'
    # 硬门槛 3：JD 明确不接受应届，而候选人经验为 0
    if '不接受应届' in gates and user_exp <= 0:
        return 'cannot_apply', '岗位不接受应届生'
    # 硬门槛 4：经验差 ≥ 3 年
    if exp_gap is not None and exp_gap >= CANNOT_APPLY_EXP_GAP:
        return 'cannot_apply', f'经验差{exp_gap:g}年(≥{CANNOT_APPLY_EXP_GAP:g}年)'
    # 硬门槛 5：薪资期望差距 > 8K
    if salary_known and salary_gap > CANNOT_APPLY_SALARY_GAP:
        return 'cannot_apply', f'薪资差距{salary_gap}K(>{CANNOT_APPLY_SALARY_GAP}K)'

    # 可直接投递：技能够 + 薪资在区间内 + 经验完全满足 + 无待确认项
    if (matched_count >= QUALIFIED_MIN_SKILLS and salary_known
            and salary_gap == 0 and exp_fully_met and degree_ok):
        return 'qualified', f'技能命中{matched_count}项，薪资匹配，学历经验满足'

    # 其余：未命中硬门槛但未达 qualified → 需优化后可投
    notes = [f'技能命中{matched_count}项']
    if matched_count < QUALIFIED_MIN_SKILLS:
        notes.append(f'缺{QUALIFIED_MIN_SKILLS - matched_count}项达标技能')
    if not salary_known:
        notes.append('薪资面议待确认')
    elif salary_gap:
        notes.append(f'薪资差{salary_gap}K')
    if exp_gap is None:
        notes.append('年限待确认')
    elif exp_gap > 0:
        notes.append(f'经验差{exp_gap:g}年')
    if '需持证' in gates and not (profile.get('certificates') or []):
        notes.append('需持证(简历未见证书)')
    return 'need_optimization', '，'.join(notes)


# ==================== 分档 ====================

def classify(score: int, category: str) -> str:
    """分数 + 分类 → tier1..tier4（INTERFACES 第 6 节）。

    tier1 = qualified 且 score≥80（优先投递）
    tier2 = qualified(未达80) 或 need_optimization 且 score≥60
    tier3 = need_optimization 且 score<60（勉强）
    tier4 = cannot_apply（不可投递）
    """
    if category == 'cannot_apply':
        return 'tier4'
    if category == 'qualified':
        return 'tier1' if score >= TIER1_MIN_SCORE else 'tier2'
    # need_optimization
    return 'tier2' if score >= TIER2_MIN_SCORE else 'tier3'
