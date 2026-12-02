import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from utils.check_run import main
from utils.log import write_json
from utils.run_log import RunLog, run_log_dir


def test_checker_reports_last_failure_and_exports_only_diagnostic_fields(tmp_path):
    log = RunLog(tmp_path, 'pipeline')
    assert log.run(log.step, 'materials', lambda: 1) == 1
    data = json.loads(log.path.read_text(encoding='utf-8'))
    data['resume_path'] = 'private-resume.pdf'
    data['steps'][0]['stderr'] = 'api_key=private-key'
    write_json(log.path, data)
    preview = RunLog(tmp_path, 'apply')
    assert preview.run(preview.step, 'preview', lambda: 0) == 0

    export = tmp_path / 'report.json'
    assert main(['--run-dir', str(tmp_path), '--export', str(export)]) == 1
    published = export.read_text(encoding='utf-8')
    assert 'private-' not in published
    pipeline, apply = json.loads(published)['invocations']
    assert pipeline['status'] == 'failed'
    assert pipeline['steps'][0]['stage'] == 'materials' and pipeline['steps'][0]['exit_code'] == 1
    assert apply['status'] == 'ok'

    retry = RunLog(tmp_path, 'pipeline')
    assert retry.run(retry.step, 'materials', lambda: 0) == 0
    assert main(['--run-dir', str(tmp_path)]) == 0
    assert main(['--run-dir', str(tmp_path), '--all']) == 1


def test_checker_detects_missing_incomplete_and_corrupt_logs(tmp_path, capsys):
    args = ['--run-dir', str(tmp_path)]
    assert main(args) == 2
    capsys.readouterr()
    file = run_log_dir(tmp_path) / ('pipeline-1-' + 'a' * 32 + '.json')
    write_json(file, {
        'entrypoint': 'pipeline', 'exit_code': None,
        'steps': [{'stage': 'crawl', 'exit_code': None, 'duration_ms': None}],
    })
    assert main(args) == 1
    assert json.loads(capsys.readouterr().out)['invocations'][0]['status'] == 'incomplete'
    file.write_text('{"api_key": "not-for-export"}', encoding='utf-8')
    assert main(args) == 1
    printed = capsys.readouterr().out
    assert json.loads(printed)['invocations'][0]['status'] == 'invalid'
    assert 'not-for-export' not in printed
