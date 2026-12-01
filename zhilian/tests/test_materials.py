import json
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from stages import gen_materials as module
from stages.parse_resume import normalize_profile
from deliver import write_application_md, render
from verify import verify_no_fabrication, verify_image


def setup_run(tmp_path):
    (tmp_path / 'state').mkdir()
    profile = normalize_profile({'name': '离线示例', 'skills': ['Python'], 'phone': '123', 'work_experience': [{'company': '示例', 'title': '研发', 'description': '使用 Python 开发工具'}]})
    jobs = [{'company': '甲/乙[测试]', 'title': '开发工程师', 'city': '杭州', 'detail_jd': 'Python 开发', 'link': 'https://example.test/job/1'}, {'company': '二公司', 'title': '测试工程师'}]
    (tmp_path / 'state/profile.json').write_text(json.dumps(profile, ensure_ascii=False), encoding='utf-8')
    (tmp_path / 'state/qualified_jobs.json').write_text(json.dumps(jobs, ensure_ascii=False), encoding='utf-8')
    (tmp_path / 'state/resume_text.txt').write_text('离线示例 Python 开发工具 123', encoding='utf-8')
    return profile


def test_metric_extraction():
    found = verify_no_fabrication.terms('吞吐提升30%，耗时20ms，使用Docker和机器学习')
    assert '30%' in found and '20ms' in found
    assert 'Docker' in found and '机器学习' in found


def test_names_and_ranges():
    assert module.safe_name('甲/乙:*?"<>|\\') == '甲乙'
    assert len(module.safe_name('中' * 30)) == 20
    assert module.parse_only('1,3-5,3', 5) == [1, 3, 4, 5]
    for value in ('0', '5-3', 'abc', '6'):
        with pytest.raises(ValueError):
            module.parse_only(value, 5)


def test_generation_clips_skills_and_writes_md(tmp_path, monkeypatch):
    profile = setup_run(tmp_path)
    def fake(prompt, **kwargs):
        assert module.RULE in prompt
        if kwargs['stage'] == 'greeting':
            return {'greeting': '使用 Python 开发工具'}
        return {'optimized_resume': dict(profile, skills=['Python', 'Kubernetes']), 'suggestions': ['突出相关项目']}
    monkeypatch.setattr(module, 'chat_json', fake)
    assert module.main([str(tmp_path), '--only', '1', '--workers', '2']) == 0
    bundle = json.loads((tmp_path / 'materials/resume_1_甲乙[测试].json').read_text(encoding='utf-8'))
    assert bundle['optimized_resume']['skills'] == ['Python']
    assert any('Kubernetes' in x for x in bundle['suggestions'])
    assert write_application_md.main([str(tmp_path), '--all']) == 0
    folder = tmp_path / 'deliver/#1-甲乙[测试]-开发工程师'
    names = {p.name for p in folder.iterdir()}
    assert names >= {'岗位信息+招呼语.md', '优化建议.md', '优化简历.md'}
    assert 'job_id.txt' in names
    assert 'Python' in (folder / '优化简历.md').read_text(encoding='utf-8')
    assert (tmp_path / 'deliver/#2-二公司-测试工程师/优化简历.md').exists()
    assert render.main([str(tmp_path), '--only', '1', '--headless']) == 0
    image = folder / '离线示例-开发工程师.png'
    assert verify_image.inspect_image(image)['width'] == 1200
    assert not verify_image.inspect_image(image)['issues']


def test_render_skips_empty_sections_and_tight_bottom(tmp_path, monkeypatch):
    from PIL import Image, ImageDraw
    profile = setup_run(tmp_path)
    profile['projects'] = [{'name': '项目', 'description': '开发工具', 'highlights': ['', '已有成果']}]
    drawn = []
    original = ImageDraw.ImageDraw.text
    def record(self, xy, text, *args, **kwargs):
        drawn.append(text)
        return original(self, xy, text, *args, **kwargs)
    monkeypatch.setattr(ImageDraw.ImageDraw, 'text', record)
    target = tmp_path / 'resume.png'
    render.render_profile(profile, target)
    assert '证书' not in drawn and '自我评价' not in drawn and '教育经历' not in drawn
    assert '• 已有成果' in drawn and '• ' not in drawn
    with Image.open(target) as image:
        bbox = image.convert('L').point(lambda value: 255 if value < 240 else 0).getbbox()
        assert 40 <= image.height - bbox[3] <= 60


def test_default_greeting_anchors_fact(tmp_path):
    from deliver.apply_guard import validate_greeting
    profile = setup_run(tmp_path)
    profile['work_experience'][0]['description'] = '订单服务重构，QPS 800→3200，引入 Redis 缓存'
    profile['skills'] = ['Python', 'FastAPI', 'Django', 'Docker']
    (tmp_path / 'state/profile.json').write_text(json.dumps(profile, ensure_ascii=False), encoding='utf-8')
    assert module.main([str(tmp_path), '--greeting-mode', 'default', '--resume-mode', 'skip']) == 0
    text = (tmp_path / 'materials/greeting_1_甲乙[测试].txt').read_text(encoding='utf-8')
    assert 60 <= len(text) <= 110
    assert '800→3200' in text and 'Docker' not in text
    assert validate_greeting(text, facts_text=json.dumps(profile, ensure_ascii=False)) == (True, [], [])


def test_partial_failure_and_skip(tmp_path, monkeypatch):
    setup_run(tmp_path)
    monkeypatch.setattr(module, 'chat_json', lambda *a, **k: (_ for _ in ()).throw(ValueError('模拟失败')))
    assert module.main([str(tmp_path), '--greeting-mode', 'default']) == 1
    assert (tmp_path / 'materials/greeting_1_甲乙[测试].txt').exists()
    assert module.main([str(tmp_path), '--greeting-mode', 'skip', '--resume-mode', 'skip']) == 0


def test_fabrication_checks_facts_not_suggestions(tmp_path):
    profile = setup_run(tmp_path)
    folder = tmp_path / 'materials'
    folder.mkdir()
    profile['skills'] += ['Docker']
    (folder / 'resume_1_test.json').write_text(json.dumps({'optimized_resume': profile, 'suggestions': ['可以学习 Kubernetes']}, ensure_ascii=False), encoding='utf-8')
    (folder / 'greeting_1_test.txt').write_text('关注到 Python 后端开发工程师 岗位，简历中的相关经历：订单服务重构。', encoding='utf-8')
    assert verify_no_fabrication.main([str(tmp_path), '--only', '1']) == 1
    report = json.loads((tmp_path / 'intermediate/verify_report.json').read_text(encoding='utf-8'))
    assert any(x['term'] == 'Docker' for x in report['suspects'])
    assert not any(x['term'] == 'Kubernetes' for x in report['suspects'])
    assert verify_no_fabrication.main([str(tmp_path), '--only', '1', '--allow', 'Docker,123', '--allow', '0']) == 0
