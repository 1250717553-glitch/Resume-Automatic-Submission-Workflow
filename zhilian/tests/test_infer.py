import json
from pathlib import Path
import sys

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
