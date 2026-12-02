"""通过本机 HTTP 服务执行真实 CLI 与 requests，不访问外网。"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]
MARKERS = {
    'parse': '只抽取原文事实，禁止编造。',
    'infer': '根据简历事实与明确偏好生成智联招聘检索参数。',
    'greeting': '为智联招聘岗位写80-120字中文口语招呼语。',
    'resume': '只做重排/精简/关键词对齐，不新增原文没有的经历或技能。',
}
PROFILE = {
    'name': '张三', 'gender': '', 'age': 0,
    'phone': '13800000000', 'email': 'zhangsan@example.com',
    'degree': '本科', 'school': '某某大学', 'major': '计算机科学与技术',
    'graduation_year': 2021, 'experience_years': 3.0,
    'current_title': '后端开发工程师', 'expected_salary': '', 'expected_city': '杭州',
    'skills': ['Python', 'FastAPI', 'Redis'],
    'work_experience': [{'company': '示例科技（杭州）有限公司', 'title': '后端开发工程师',
                         'start': '2021.07', 'end': '2024.06',
                         'description': '负责订单服务重构，QPS 800→3200'}],
    'projects': [], 'education': [{'school': '某某大学', 'major': '计算机科学与技术',
                                  'degree': '本科', 'start': '2017.09', 'end': '2021.06'}],
    'certificates': [], 'self_evaluation': '',
}
GREETING = '订单服务重构和接口优化是我做过的方向，用过Python、FastAPI和Redis，订单服务QPS从800提升到3200，也做过对账系统。相关工作过程和项目经历已经整理在简历里，可以结合岗位的实际需求进一步沟通。'


def test_e2e_fake_llm(tmp_path):
    for stage, template in [('parse', 'resume_parse'), ('infer', 'crawl_params'), ('greeting', 'greeting'), ('resume', 'resume_optimize')]:
        assert MARKERS[stage] in (ROOT / 'scripts/prompts' / f'{template}.st').read_text(encoding='utf-8')
    requests_seen, server_errors = [], []
    responses = {
        'parse': PROFILE,
        'infer': {'keywords': ['Python 后端'], 'cities': [{'name': '杭州', 'code': '653'}],
                  'count_per_keyword': 20, 'match_mode': 'quick', 'top_n': 10,
                  'min_count': 5, 'filters': {}, 'source': 'infer',
                  'roles': [{'title': '后端开发工程师', 'keywords': ['Python 后端'], 'evidence_ids': [1, 2]}]},
        'greeting': {'greeting': GREETING},
        'resume': {'optimized_resume': PROFILE, 'suggestions': ['优先展示订单服务重构经历。']},
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            try:
                assert self.path == '/v1/chat/completions'
                assert self.headers.get('Authorization') == 'Bearer test-key'
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])).decode('utf-8'))
                assert body['model'] == 'fake-model'
                prompt = '\n'.join(message['content'] for message in body['messages'])
                stages = [name for name, marker in MARKERS.items() if marker in prompt]
                assert len(stages) == 1, f'无法唯一识别提示词阶段：{stages}'
                stage = stages[0]
                requests_seen.append(stage)
                content = json.dumps(responses[stage], ensure_ascii=False)
                data = json.dumps({'choices': [{'message': {'content': content}, 'finish_reason': 'stop'}],
                                   'usage': {'prompt_tokens': 10, 'completion_tokens': 10, 'total_tokens': 20}}, ensure_ascii=False).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except Exception as exc:
                server_errors.append(str(exc))
                self.send_error(500, 'fake service rejected request')

    try:
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    except OSError as exc:
        pytest.skip(f'环境不能绑定本机测试端口：{exc}')
    server.daemon_threads = True
    worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
    worker.start()
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(('ZHAOPIN_LLM_', 'LLM_', 'OPENAI_', 'ANTHROPIC_'))}
    env.update(PYTHONPATH=str(ROOT / 'scripts'), PYTHONUTF8='1',
               ZHAOPIN_LLM_PROVIDER='openai', ZHAOPIN_LLM_BASE_URL=f'http://127.0.0.1:{server.server_port}/v1',
               ZHAOPIN_LLM_API_KEY='test-key', ZHAOPIN_LLM_MODEL='fake-model',
               ZHAOPIN_LLM_TIMEOUT='2', ZHAOPIN_LLM_MAX_RETRIES='0',
               DSH_STATE_DIR=str(tmp_path / '全局状态'), NO_PROXY='127.0.0.1,localhost')
    runs = tmp_path / '中文 运行'
    env['ZHAOPIN_RUNS_DIR'] = str(runs)
    deadline = time.monotonic() + 14

    def execute(script, *args):
        command = [sys.executable, str(ROOT / 'scripts' / script), *map(str, args)]
        result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True,
                                encoding='utf-8', timeout=max(0.1, deadline - time.monotonic()))
        assert result.returncode == 0, f'{script} 退出 {result.returncode}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}\nHTTP错误：{server_errors}'
        return result

    def read_json(relative):
        return json.loads((run / relative).read_text(encoding='utf-8'))

    try:
        first = execute('pipeline.py', ROOT / 'tests/fixtures/sample_resume.md', '--to', 'infer',
                        '--model', 'fake-model', '--api-key', 'test-key')
        assert 'test-key' not in first.stdout + first.stderr
        run = Path((runs / 'LATEST.txt').read_text(encoding='utf-8').strip())
        assert run.parent == runs
        profile = read_json('state/profile.json')
        assert profile['name'] == '张三' and profile['experience_years'] == 3.0
        assert set(profile['skills']) >= {'Python', 'FastAPI', 'Redis'}
        assert (run / 'state/resume_text.txt').read_text(encoding='utf-8').strip()
        params = read_json('state/crawl_params.json')
        assert params['keywords'] == ['Python 后端'] and params['cities'][0]['code'] == '653'
        assert params['source'] == 'infer'
        roles = read_json('state/role_recommendations.json')
        assert roles['roles'][0]['evidence'] == ['后端开发工程师', 'Python']
        job = {'job_id': 'local-test', 'title': 'Python 后端工程师', 'company': '示例公司',
               'link': 'https://jobs.zhaopin.com/local-test.htm', 'city': '杭州', 'salary': '15-25K',
               'degree': '本科', 'experience': '3年', 'skills': 'Python|FastAPI|Redis',
               'detail_jd': 'Python、FastAPI、Redis，负责订单服务与接口优化。'}
        (run / 'state/qualified_jobs.json').write_text(json.dumps([job], ensure_ascii=False), encoding='utf-8')
        execute('pipeline.py', '--run-dir', run, '--from', 'materials', '--to', 'render')
        greetings = list((run / 'materials').glob('greeting_1_*.txt'))
        resumes = list((run / 'materials').glob('resume_1_*.json'))
        assert len(greetings) == len(resumes) == 1
        assert greetings[0].read_text(encoding='utf-8') == GREETING
        assert json.loads(resumes[0].read_text(encoding='utf-8'))['optimized_resume']['name'] == '张三'
        records = [json.loads(line) for line in (run / 'intermediate/llm_usage.jsonl').read_text(encoding='utf-8').splitlines()]
        assert len(records) == 4 and all(record['ok'] for record in records)
        assert {record['stage'] for record in records} == {'parse', 'infer', 'greeting', 'resume'}
        assert all(record['prompt_tokens'] == record['completion_tokens'] == 10 for record in records)
        assert read_json('intermediate/verify_report.json')['ok']
        assert list((run / 'deliver').rglob('*.png'))
        preview = execute('deliver/apply.py', run, '--no-image')
        assert '演练完成' in preview.stdout
        preflight = execute('deliver/apply.py', run, '--check')
        assert '可执行 1 条' in preflight.stdout
        diagnostics = execute('utils/check_run.py', '--run-dir', run, '--all')
        invocations = json.loads(diagnostics.stdout)['invocations']
        assert [record['status'] for record in invocations] == ['ok', 'ok', 'ok', 'ok']
        assert invocations[-1]['steps'][0]['stage'] == 'preflight'
        assert [step['stage'] for step in invocations[1]['steps']] == [
            'llm_check', 'materials', 'write_application_md', 'verify', 'render',
        ]
        assert sorted(requests_seen) == ['greeting', 'infer', 'parse', 'resume']
        assert not server_errors
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=1)
