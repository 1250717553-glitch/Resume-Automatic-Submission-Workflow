# -*- coding: utf-8 -*-
"""经历路由：用代码判断该用哪段经历，不交给模型猜。

三种路由：
  industrial  —— 工业/制造/能源/装备类岗位，用「水厂中控驻场」经历
  functional  —— 职能/中后台类岗位，用「智能填报/文档核验」经历
  software    —— 纯互联网/软件/产品类，只用软件项目，严禁提水厂
"""
import re

# 工业信号
INDUSTRIAL_KW = ['制造', '能源', '装备', '工厂', '产线', '重工', '车间', '生产线',
                 '机械设备', '重型', '冶金', '化工', '电力', '锂电', '储能',
                 '水务', '环保', '废水', '水处理']

# 职能/中后台信号（出现这些时，即使是制造业也走 functional）
FUNCTIONAL_KW = ['职能', '中后台', '内部系统', 'HR', '人力资源', '财务', '行政',
                 '采购', '法务', '内控', 'OA', 'ERP', '员工', '人事']

# 水厂经历的标记词（后置校验用）
WATER_MARKS = ['水务', '水厂', '中控', '驻场', '废水站', '日报编制']

# 软件经历的标记词
SOFT_MARKS = ['表单', '引擎', '知识库', '视频分析', 'Agent', '工具']


def route_experience(company='', position='', jd=''):
    """返回 'industrial' | 'functional' | 'software'。"""
    text = (company or '') + ' ' + (position or '') + ' ' + (jd or '')

    has_ind = any(k in text for k in INDUSTRIAL_KW)
    has_func = any(k in text for k in FUNCTIONAL_KW)

    # 职能类优先（制造业的职能岗，用智能填报比用产线经历更对）
    if has_func:
        return 'functional'
    if has_ind:
        return 'industrial'
    return 'software'


# 各路由对应允许/禁止提的经历
ROUTE_RULES = {
    'industrial': {
        'must': ['水厂', '中控', '驻场'],
        'ban': [],
        'hint': '【本岗位是工业/制造类】正文必须调用「水厂中控实习」经历：'
                '驻场发现日报编制痛点 → 写脚本从 1 小时压到 5 分钟 → 推广给同岗同事。'
                '不要提纯软件项目堆砌。',
    },
    'functional': {
        'must': [],
        'ban': ['水厂', '中控', '废水', '驻场'],
        'hint': '【本岗位是职能/中后台类】正文用「智能填报 / 文档核验」工具经历，'
                '强调流程自动化、内部提效。不要提水厂驻场。',
    },
    'software': {
        'must': [],
        'ban': ['水务', '水厂', '中控', '驻场', '废水站'],
        'hint': '【本岗位是纯互联网/软件类】正文只用「自动表单引擎 / 视频分析工作台 / '
                'Agent 工具」等软件项目。严禁提水务、水厂、中控、驻场、土木、给排水。',
    },
}


def get_route_hint(route):
    return ROUTE_RULES.get(route, {}).get('hint', '')


def check_route_compliance(greeting, route):
    """后置校验：招呼语是否违反路由规则。返回问题列表。"""
    problems = []
    rules = ROUTE_RULES.get(route, {})
    g = greeting or ''

    for w in rules.get('ban', []):
        if w in g:
            problems.append('路由=%s 但出现禁用经历词「%s」' % (route, w))

    if route == 'industrial':
        if not any(w in g for w in rules.get('must', [])):
            problems.append('路由=industrial 但未提到水厂/中控/驻场经历')

    return problems


def scrub_forbidden(text, route):
    """兜底清洗：把不该出现的经历词删掉。"""
    rules = ROUTE_RULES.get(route, {})
    out = text or ''
    for w in rules.get('ban', []):
        out = out.replace(w, '')
    return re.sub(r'\s{2,}', ' ', out).strip()
