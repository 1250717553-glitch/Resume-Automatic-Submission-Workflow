import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from stages import infer_params as module


def setup_profile(tmp_path):
    (tmp_path / 'state').mkdir()
    (tmp_path / 'state/profile.json').write_text(json.dumps({'skills': ['Python'], 'expected_city': '杭州'}), encoding='utf-8')


def test_overrides(tmp_path, monkeypatch):
    setup_profile(tmp_path)
    monkeypatch.setattr(module, 'chat_json', lambda *a, **k: {'keywords': ['旧词'], 'cities': ['杭州'], 'count_per_keyword': 77, 'match_mode': 'bad', 'filters': {'salary': '5K'}})
    assert module.main([str(tmp_path), '--city', '上海', '--keywords', 'Go,后端', '--count', '0', '--match-mode', 'deep', '--salary', '20K', '--degree', '本科']) == 0
    data = json.loads((tmp_path / 'state/crawl_params.json').read_text(encoding='utf-8'))
    assert data['cities'][0] == {'name': '上海', 'code': '538'}
    assert module.city_entry({'name': None, 'code': 'made-up'}) == {'name': '', 'code': ''}
    assert data['keywords'] == ['Go', '后端']
    assert data['count_per_keyword'] == 0 and data['match_mode'] == 'deep'
    assert data['filters']['salary'] == '20K' and data['filters']['degree'] == '本科'


def test_fallback(tmp_path, monkeypatch):
    setup_profile(tmp_path)
    monkeypatch.setattr(module, 'chat_json', lambda *a, **k: (_ for _ in ()).throw(ValueError('离线')))
    assert module.main([str(tmp_path)]) == 0
    data = json.loads((tmp_path / 'state/crawl_params.json').read_text(encoding='utf-8'))
    assert data['source'] == 'fallback'
    assert data['keywords'] == ['Python'] and data['cities'][0]['name'] == '杭州'


def test_recommendations_require_evidence_from_the_current_resume(tmp_path, monkeypatch):
    setup_profile(tmp_path)
    monkeypatch.setattr(module, 'chat_json', lambda *a, **k: {'roles': [
        {'title': '后端开发', 'keywords': ['Python 后端'], 'evidence_ids': [1, 1, 999]},
        {'title': '机械设计', 'evidence_ids': [999]},
    ]})
    assert module.main([str(tmp_path)]) == 0
    report = json.loads((tmp_path / 'state/role_recommendations.json').read_text(encoding='utf-8'))
    assert report == {'source': 'llm', 'roles': [
        {'title': '后端开发', 'keywords': ['Python 后端'], 'evidence': ['Python']},
    ]}
    assert json.loads((tmp_path / 'state/crawl_params.json').read_text(encoding='utf-8'))['keywords'] == ['Python 后端']


def test_offline_recommendations_reuse_titles_and_skills(tmp_path, monkeypatch):
    setup_profile(tmp_path)
    (tmp_path / 'state/profile.json').write_text(json.dumps({
        'current_title': '报表专员', 'skills': ['SQL', 'Tableau'],
        'projects': [{'description': '未使用 Python 或 Django'}],
    }), encoding='utf-8')
    monkeypatch.setattr(module, 'chat_json', lambda *a, **k: pytest.fail('离线模式不得调用模型'))
    assert module.main([str(tmp_path), '--offline']) == 0
    report = json.loads((tmp_path / 'state/role_recommendations.json').read_text(encoding='utf-8'))
    assert report['source'] == 'rules'
    assert [role['title'] for role in report['roles']] == ['报表专员', '数据分析']
    assert report['roles'][1]['evidence'] == ['SQL', 'Tableau']


def test_missing_resume_evidence_requires_an_explicit_search_direction(tmp_path, monkeypatch):
    setup_profile(tmp_path)
    (tmp_path / 'state/profile.json').write_text('{"degree":"大专"}', encoding='utf-8')
    monkeypatch.setattr(module, 'chat_json', lambda *a, **k: {'keywords': ['开发']})
    assert module.main([str(tmp_path)]) == 1
    params = tmp_path / 'state/crawl_params.json'
    assert json.loads(params.read_text(encoding='utf-8'))['keywords'] == []
    assert json.loads((tmp_path / 'state/role_recommendations.json').read_text(encoding='utf-8'))['roles'] == []
    assert module.main([str(tmp_path), '--offline', '--keywords', '采购助理']) == 0
    assert json.loads(params.read_text(encoding='utf-8'))['keywords'] == ['采购助理']
