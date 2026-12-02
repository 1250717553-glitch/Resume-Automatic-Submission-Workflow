import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from stages import parse_resume as module


def test_txt_profile_without_null(tmp_path, monkeypatch):
    source = tmp_path / 'resume.txt'
    source.write_text('张三 Python 本科 2024年毕业', encoding='utf-8')
    monkeypatch.setattr(module, 'chat_json', lambda *a, **k: {'name': '张三', 'skills': ['Python', None], 'phone': None, 'projects': [{'name': '系统', 'highlights': [None, '开发']}], 'age': None})
    run = tmp_path / 'run'
    assert module.main([str(source), '--output-dir', str(run)]) == 0
    data = json.loads((run / 'state/profile.json').read_text(encoding='utf-8'))
    assert data['phone'] == '' and data['age'] == 0
    assert data['skills'] == ['Python']
    assert data['projects'][0]['highlights'] == ['开发']
    assert data['experience_years'] == 0.0
    assert data['experience_years_known'] is False
    assert 'null' not in json.dumps(data)
    assert (run / 'state/resume_text.txt').read_text(encoding='utf-8').startswith('张三')
    assert '缺失必填项：phone' in json.loads((run / 'state/profile_validation.json').read_text(encoding='utf-8'))['issues']
    monkeypatch.setattr(module, 'chat_json', lambda *a, **k: (_ for _ in ()).throw(AssertionError('已有文件不应调用')))
    assert module.main([str(source), '--output-dir', str(run)]) == 0


def test_explicit_zero_years_remains_known(tmp_path, monkeypatch):
    source = tmp_path / 'resume.txt'
    source.write_text('张三，本科，尚无工作经验。', encoding='utf-8')
    monkeypatch.setattr(module, 'chat_json',
                        lambda *args, **kwargs: {'experience_years': 0, 'experience_years_known': True})
    run = tmp_path / 'run'

    assert module.main([str(source), '--output-dir', str(run)]) == 0
    profile = json.loads((run / 'state/profile.json').read_text(encoding='utf-8'))
    assert profile['experience_years'] == 0.0 and profile['experience_years_known'] is True


def test_invalid_json_leaves_no_profile(tmp_path, monkeypatch):
    source = tmp_path / 'resume.md'
    source.write_text('测试简历', encoding='utf-8')
    def bad(*a, **kwargs):
        assert kwargs['max_retries'] == 1
        raise ValueError('JSON 解析重试后失败')
    monkeypatch.setattr(module, 'chat_json', bad)
    assert module.main([str(source), '--output-dir', str(tmp_path / 'run')]) == 1
    assert not (tmp_path / 'run/state/profile.json').exists()


def test_validation_conflicts():
    profile = module.normalize_profile({'experience_years': 10, 'graduation_year': 1800, 'work_experience': [{'start': '2023-01', 'end': '2024-01'}]})
    report = module.validate_profile(profile)
    assert any('毕业年份' in x for x in report['warnings'])
    assert any('矛盾' in x for x in report['warnings'])


def test_distinct_resumes_cannot_reuse_another_run(tmp_path, monkeypatch):
    first, second, run = tmp_path / 'backend.md', tmp_path / 'analysis.md', tmp_path / 'run'
    first.write_text('负责 Python 后端服务。', encoding='utf-8')
    second.write_text('使用 Tableau 制作业务看板。', encoding='utf-8')
    calls = []

    def fake(prompt, **kwargs):
        calls.append(prompt)
        return {'skills': ['Python']} if 'Python' in prompt else {'skills': ['Tableau']}

    monkeypatch.setattr(module, 'chat_json', fake)
    assert module.main([str(first), '--run-dir', str(run)]) == 0
    assert module.main([str(second), '--run-dir', str(run)]) == 1
    assert module.main([str(second), '--run-dir', str(run), '--force']) == 1
    assert len(calls) == 1
    assert (run / 'state/resume_text.txt').read_text(encoding='utf-8') == first.read_text(encoding='utf-8')
    other = tmp_path / 'analysis'
    assert module.main([str(second), '--run-dir', str(other)]) == 0
    assert json.loads((other / 'state/profile.json').read_text(encoding='utf-8'))['skills'] == ['Tableau']
