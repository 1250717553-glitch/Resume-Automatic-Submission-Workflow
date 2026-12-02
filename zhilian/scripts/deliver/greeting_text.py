"""生成与校验招呼语时使用相同的岗位称呼。"""
import re


def spaced(value):
    value = re.sub(r'([\u4e00-\u9fff])([A-Za-z0-9])', r'\1 \2', str(value or ''))
    return re.sub(r'([A-Za-z0-9])([\u4e00-\u9fff])', r'\1 \2', value).strip()


def job_target(job):
    company, title = spaced(job.get('company')), spaced(job.get('title'))
    return f'{company} 的 {title}' if company and title else company or title


def candidate_text(text, job):
    """仅移除开头完整引用的当前公司和职位，同样的词出现在正文时仍须核查。"""
    target = job_target(job)
    if not target:
        return text
    opening = r'\s*'.join(re.escape(part) for part in f'关注到 {target} 岗位'.split())
    return re.sub(r'^\s*' + opening + r'\s*[,，]', '', text, count=1, flags=re.I)
