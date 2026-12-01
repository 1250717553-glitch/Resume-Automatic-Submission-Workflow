# -*- coding: utf-8 -*-
"""求职避坑硬规则 —— 从 F:/求职避坑知识库库 的 9 张「一票否决」风险卡提炼。

只做第 1 层：关键词硬匹配。命中即拦截，零成本、零延迟。
不做语义判断（那是第 2 层 LLM 的事），不做新骗局发现（那是离线分析的活）。

设计原则：宁可放过，绝不误杀。
- HIGH_CONF：单独出现即可拦截（骗局专有词）
- NEED_COMBO：必须两个词同时出现才拦（避免「培训」这类通用词误杀）
"""
import re

# ── R001 培训贷 ──────────────────────────────────────────
# 「包就业」「包分配」「学徒制」+ 收费/贷款
R001_HIGH = [
    '培训贷', '助学分期', '信用分期', '岗前培训费', '培训费分期',
    '先培训后就业', '包就业', '包分配工作', '学完包上岗',
    '招转培', '以招代培', '培训即就业',
]
R001_COMBO = [
    (['培训', '分期'], 1), (['培训', '贷款'], 1),
    (['学费', '分期'], 1), (['包就业', '缴费'], 1),
]

# ── R007 收费陷阱 ────────────────────────────────────────
R007_HIGH = [
    '入职押金', '服装费', '体检费自理', '工装费', '岗位保证金',
    '培训费自理', '先交钱', '付费入职', '缴纳保证金才能入职',
    '收取押金', '扣留工资', '介绍费', '中介费',
]
R007_COMBO = [
    (['押金', '入职'], 1), (['收费', '面试'], 1),
    (['费用', '上岗'], 1), (['缴纳', '服装'], 1),
]

# ── R014 入职扣押证件 ────────────────────────────────────
R014_HIGH = [
    '上交身份证原件', '扣押身份证', '身份证原件交由公司保管',
    '证件统一保管', '上缴毕业证原件', '代为保管证件',
]
R014_COMBO = [
    # 原件类必须配「扣押类动词」；单有「原件」会把「入职时查验原件」这种正常核验误杀
    (['身份证', '上交'], 1), (['身份证', '保管'], 1),
    (['毕业证', '上交'], 1), (['毕业证', '保管'], 1),
    (['证件', '上交'], 1), (['证件', '统一保管'], 1),
    (['手机', '统一保管'], 1),
]

# ── R015 传销招聘 ────────────────────────────────────────
R015_HIGH = [
    '五级三晋制', '拉人头', '发展下线', '团队计酬', '层级返利',
    '交纳入门费', '认购商品加入', '人头费',
]
R015_COMBO = [
    (['发展', '下线'], 1), (['层级', '返利'], 1),
    (['入门费', '加入'], 1), (['拉人', '提成'], 1),
]

# ── R016 境外高薪务工拐骗 ────────────────────────────────
R016_HIGH = [
    '包机票', '包吃住包机票', '出国劳务', '境外务工', '免签务工',
    '落地签务工', '走小路出境', '偷渡',
]
R016_COMBO = [
    (['东南亚', '高薪'], 1), (['缅甸', '高薪'], 1),
    (['柬埔寨', '高薪'], 1), (['迪拜', '高薪'], 1),
    (['境外', '包机票'], 1), (['出国', '包吃住'], 1),
]

# ── R037 线上兼职垫付返利诈骗 ────────────────────────────
R037_HIGH = [
    '垫付', '返利', '刷单', '连单', '组合单', '解冻费',
    '充值返佣', '先垫后返', '做单返现',
]
R037_COMBO = [
    (['垫付', '返'], 1), (['先付', '返利'], 1),
    (['任务', '充值'], 1), (['提现', '保证金'], 1),
]

# ── R006 公司资质造假（JD 侧可判的部分）────────────────
R006_HIGH = [
    '无需营业执照', '无实体办公', '在家办公日结', '零门槛日入过千',
]
R006_COMBO = [
    (['日结', '轻松'], 1), (['日入', '过千'], 1),
]

# ── R038 裸聊私密影像敲诈 / R039 色情擦边 ────────────────
R038_HIGH = ['裸聊', '私密影像', '视频裸', '陪聊', '裸照']
R038_COMBO = [(['陪', '聊天'], 0)]   # 不启用，太容易误伤

R039_HIGH = ['擦边', '主播陪玩', '颜值主播', '夜场', '酒水促销']
R039_COMBO = [['夜场', '包吃住'], 1]

# ── 汇总表 ───────────────────────────────────────────────
RULES = {
    'R001': ('培训贷', R001_HIGH, R001_COMBO),
    'R006': ('公司资质造假', R006_HIGH, R006_COMBO),
    'R007': ('收费陷阱', R007_HIGH, R007_COMBO),
    'R014': ('入职扣押证件', R014_HIGH, R014_COMBO),
    'R015': ('传销招聘', R015_HIGH, R015_COMBO),
    'R016': ('境外高薪务工拐骗', R016_HIGH, R016_COMBO),
    'R037': ('线上兼职垫付返利诈骗', R037_HIGH, R037_COMBO),
    'R038': ('裸聊私密影像敲诈', R038_HIGH, R038_COMBO),
    'R039': ('色情擦边岗位招聘', R039_HIGH, R039_COMBO),
}

# 否定语境：这些词出现时，「押金」「交费」等可能是正常描述
NEGATION = ['不收取任何费用', '无需缴纳', '不收费', '无押金', '没有任何费用',
            '免费入职', '不扣押证件', '不收取押金']


def _norm(text):
    """归一化：去掉空格和常见分隔符，统一全半角。"""
    t = (text or '')
    t = t.replace('（', '(').replace('）', ')').replace('，', ',')
    t = re.sub(r'\s+', '', t)
    return t.lower()




# ── 误判修正补丁（2026-11-29 实测后加）──────────────────
# 实测 361 个岗位，5 个拦截里 3 个是误判，全部来自「否定语境」和「通用词」：
#
# 误判1 牧原食品「带薪培训、免费住宿」: 「培训」是福利不是收费
# 误判2 奇点科技「入职时查验原件」: 是核验不是扣押
# 误判3 图拉斯「不刷单，不玩骚操作」: 否定句被判成正面命中
#
# 对策：
# 1. 所有关键词匹配前先做否定语境剥离
# 2. 「带薪培训」这类正面词加入白名单，匹配时先剔除

# 正向白名单：命中这些片段时，先把片段从文本里删掉再匹配
WHITELIST_PHRASES = [
    '带薪培训', '免费培训', '培训免费', '岗前带薪培训',
    '不刷单', '不玩骚操作', '杜绝刷单', '拒绝刷单', '严禁刷单',
    '不收取任何费用', '无需缴纳', '不收费', '无押金',
    '入职时查验原件', '查验毕业证', '学信网查验', '福利贷款', '购房贷款', '入职时查验原件', '查验毕业证', '查验学位证', '核验原件',
    '无需经验', '经验不限',
]

# 「查验原件」不是扣押，要单独排除
R014_HIGH = [k for k in R014_HIGH if k != '查验原件']
R014_COMBO = [(w, n) for w, n in R014_COMBO if '原件' not in w[0]]



# 反诈声明语境：公司主动声明「谨防他人冒用我司名义诈骗」时，段内的风险词不计
ANTI_FRAUD_CONTEXT = [
    '假冒我司', '冒用我司', '冒充我司', '不法分子', '与我司无关',
    '谨防诈骗', '警惕诈骗', '均与我司无关', '请勿轻信',
    '任何以我司名义', '非我司官方',
]

def _strip_whitelist(text):
    """把正向白名单短语从文本中删掉，避免否定句/福利描述被误判。"""
    for p in WHITELIST_PHRASES:
        text = text.replace(_norm(p), '')
    return text


def _near(text, words, window=40):
    """所有词是否在 window 字符内相邻出现。"""
    idxs = []
    for w in words:
        pos = text.find(_norm(w))
        if pos < 0:
            return False
        idxs.append(pos)
    return (max(idxs) - min(idxs)) <= window


def screen_job(job):
    """硬规则筛查单个岗位。

    返回 (blocked: bool, hit: dict|None)
    hit = {'card': 'R007', 'name': '收费陷阱', 'evidence': '原话片段', 'rule': 'hard|combo'}
    """
    fields = [
        str(job.get('职位', '')),
        str(job.get('岗位要求和职责', '')),
        str(job.get('公司信息', '')),
        str(job.get('福利标签', '')),
    ]
    jd = _strip_whitelist(_norm(' '.join(fields)))
    if not jd:
        return False, None

    # 反诈声明语境：公司主动打假时，整段风险词不计
    anti_fraud = any(_norm(a) in jd for a in ANTI_FRAUD_CONTEXT)
    if anti_fraud:
        return False, None

    # 否定语境：整段声明「不收费」时，跳过收费类检查
    safe_context = any(_norm(n) in jd for n in NEGATION)

    for card, (name, highs, combos) in RULES.items():
        # 收费/押金类卡片在「明确声明不收费」时跳过
        if safe_context and card in ('R007', 'R001'):
            continue

        for kw in highs:
            k = _norm(kw)
            if k and k in jd:
                return True, {'card': card, 'name': name,
                              'evidence': _excerpt(job, kw), 'rule': 'hard'}

        for combo in combos:
            if not isinstance(combo, tuple) or len(combo) < 2:
                continue
            words = [w for w in combo[0] if w]
            if len(words) < 2:
                continue
            if _near(jd, words, window=40):
                return True, {'card': card, 'name': name,
                              'evidence': _excerpt(job, words[0]), 'rule': 'combo'}

    return False, None


def _excerpt(job, keyword, width=40):
    """从 JD 原文里截取包含关键词的一段，作为证据。"""
    text = str(job.get('岗位要求和职责', '')) or str(job.get('职位', ''))
    if not text:
        return keyword
    pos = text.find(keyword)
    if pos < 0:
        # 可能是组合里的某个词
        for w in keyword.split('+'):
            pos = text.find(w)
            if pos >= 0:
                break
    if pos < 0:
        return keyword
    start = max(0, pos - width // 2)
    return text[start:start + width].replace('\n', ' ').strip()


if __name__ == '__main__':
    import sys, json, csv, glob, os
    os.chdir(r'D:\投递简历\boss-crawler-skill')
    rows = []
    for f in glob.glob('assets/post_data/custom/*.csv'):
        with open(f, encoding='utf-8-sig') as fh:
            rows += list(csv.DictReader(fh))
    seen = set()
    uniq = []
    for r in rows:
        k = (r.get('link') or '').strip()
        if not k or k in seen:
            continue
        seen.add(k)
        uniq.append(r)

    hits = []
    for r in uniq:
        blocked, hit = screen_job(r)
        if blocked:
            hits.append((r, hit))

    print('总岗位: %d | 拦截: %d (%.1f%%)' % (len(uniq), len(hits), 100.0 * len(hits) / max(1, len(uniq))))
    print()
    from collections import Counter
    c = Counter(h[1]['card'] + ' ' + h[1]['name'] for h in hits)
    for k, v in c.most_common():
        print('  %-28s %d' % (k, v))
    print()
    for r, hit in hits[:20]:
        print('  [%s] %-18s %-22s' % (hit['card'], str(r.get('公司', ''))[:16], str(r.get('职位', ''))[:20]))
        print('        证据: %s' % hit['evidence'][:60])
