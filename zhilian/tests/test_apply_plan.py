import builtins
import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import paths
from deliver import apply, apply_guard


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, 'sent_ledger_path', lambda: str(tmp_path / 'ledger.json'))
    for name in ('state', 'materials', 'deliver'):
        (tmp_path / name).mkdir()
    return tmp_path


def jobs():
    return [{'company': '星河科技', 'title': '后端开发', 'link': 'https://jobs.zhaopin.com/1.htm'},
            {'company': '远山科技', 'title': '测试开发', 'link': 'https://jobs.zhaopin.com/2.htm'}]


def test_plan_missing_link_and_greeting(run):
    data = jobs()
    data[0]['link'] = ''
    plan = apply.build_plan(run, data, [1, 2], '', True)
    assert plan[0]['skip'] and '无 link' in plan[0]['skip_reason']
    assert plan[1]['skip'] and '缺招呼语' in plan[1]['skip_reason']


def test_missing_image_does_not_skip_and_shared_greeting(run):
    plan = apply.build_plan(run, jobs(), [1], '', True, shared_greeting='能独立完成接口设计与测试。')
    assert not plan[0]['skip']
    assert plan[0]['image'] == '' and '不跳过' in plan[0]['skip_reason']


def test_shared_image_and_material_greeting(run):
    (run / 'materials/greeting_1_星河科技.txt').write_text('熟悉接口设计与自动化测试。', encoding='utf-8')
    image = run / 'shared.png'
    image.write_bytes(b'image')
    plan = apply.build_plan(run, jobs(), [1], '', True, shared_image=image)
    assert not plan[0]['skip']
    assert plan[0]['image'] == str(image.resolve())
    assert plan[0]['greeting'].startswith('熟悉')
    assert apply.build_plan(run, jobs(), [1], '', False, shared_image=image)[0]['image'] == ''


def test_deliver_image_and_edited_markdown(run):
    folder = run / 'deliver/#1-星河科技-后端开发'
    folder.mkdir()
    (folder / '候选人-后端开发.png').write_bytes(b'image')
    (folder / '岗位信息+招呼语.md').write_text('## 招呼语\n\n参与接口测试。\n\n## 其他\n忽略', encoding='utf-8')
    plan = apply.build_plan(run, jobs(), [1], '候选人', True)
    assert plan[0]['image'].endswith('.png')
    assert plan[0]['greeting'] == '参与接口测试。'


def test_plan_ledger_skip(run):
    apply_guard.record_sent(jobs()[0]['link'], '星河', '', '')
    plan = apply.build_plan(run, jobs(), [1], '', False, shared_greeting='能完成接口设计。')
    assert plan[0]['skip'] and '已投递' in plan[0]['skip_reason']


def test_main_dry_run_never_imports_browser(run, monkeypatch, capsys):
    (run / 'state/qualified_jobs.json').write_text(json.dumps(jobs()), encoding='utf-8')
    monkeypatch.delitem(sys.modules, 'DrissionPage', raising=False)
    real_import = builtins.__import__
    def guarded_import(name, *args, **kwargs):
        assert not name.startswith('DrissionPage'), 'dry-run imported browser'
        return real_import(name, *args, **kwargs)
    monkeypatch.setattr(builtins, '__import__', guarded_import)
    assert apply.main([str(run), '--greeting', '熟悉接口设计与测试。']) == 0
    assert 'DrissionPage' not in sys.modules
    assert '演练完成' in capsys.readouterr().out


def test_only_validation():
    assert apply._parse_indexes('1,3-5', 5) == [1, 3, 4, 5]
    with pytest.raises(ValueError):
        apply._parse_indexes('0,3', 5)


def test_click_without_readback_is_unverified(monkeypatch):
    monkeypatch.setattr(apply, '_open_checked_job', lambda page, link: None)
    class Page:
        def get(self, link):
            pass
    monkeypatch.setattr(apply, '_captcha', lambda page: None)
    monkeypatch.setattr(apply, '_applied', lambda page: False)
    monkeypatch.setattr(apply, '_find', lambda page, name, timeout=0.3: (object(), 'x') if name == 'apply_button' else (None, ''))
    monkeypatch.setattr(apply, '_click', lambda page, name: name == 'apply_button')
    monkeypatch.setattr(apply, '_wait_applied', lambda *args: False)
    monkeypatch.setattr(apply, '_send_greeting', lambda *args: pytest.fail('申请未确认时不得发送招呼语'))
    monkeypatch.setattr(apply.time, 'sleep', lambda seconds: None)
    assert apply._deliver_one(Page(), {'link': 'x'}, {'can_chat': False})[0] == 'unverified'


def test_no_visible_entry_is_planned_without_clicks(monkeypatch):
    monkeypatch.setattr(apply, '_open_checked_job', lambda page, link: None)
    calls = []
    class Page:
        def get(self, link):
            pass
    monkeypatch.setattr(apply, '_captcha', lambda page: None)
    monkeypatch.setattr(apply, '_applied', lambda page: False)
    monkeypatch.setattr(apply, '_find', lambda *args, **kw: (None, ''))
    monkeypatch.setattr(apply, '_click', lambda page, name: calls.append(name) or True)
    status, note = apply._deliver_one(Page(), {'link': 'x'}, {})
    assert status == 'planned' and not calls


def test_apply_button_can_lead_directly_to_success_toast(monkeypatch):
    clicks = []
    page = SimpleNamespace()
    item = {'link': jobs()[0]['link']}

    def find(page, name, timeout=0.3):
        if name == 'success_toast' and clicks == ['apply_button']:
            return object(), 'success_toast'
        return None, ''

    monkeypatch.setattr(apply, '_open_checked_job', lambda page, link: None)
    monkeypatch.setattr(apply, '_open_path', lambda page: 'A')
    monkeypatch.setattr(apply, '_captcha', lambda page: None)
    monkeypatch.setattr(apply, '_find', find)
    monkeypatch.setattr(apply, '_click', lambda page, name: clicks.append(name) or True)
    monkeypatch.setattr(apply.time, 'sleep', lambda seconds: None)
    monkeypatch.setattr(apply, '_send_greeting', lambda page, item: (True, '招呼语已回读'))

    status, note = apply._deliver_one(page, item, jobs()[0])

    assert status == 'sent' and '招呼语已回读' in note
    assert clicks == ['apply_button']


def test_job_text_does_not_confirm_submission():
    class Page:
        def __init__(self, text):
            self.text = text

        def ele(self, locator, timeout):
            contains = re.search(r"contains\(text\(\),'([^']+)'\)", locator)
            if (contains and contains[1] in self.text) or locator == f'text={self.text}':
                return SimpleNamespace(text=self.text)
            return None

    assert not apply._application_confirmed(Page('投递成功后两个工作日内联系。'))
    assert not apply._application_confirmed(Page('已投递同岗位的求职者请勿重复投递。'))
    assert apply._application_confirmed(Page('已向对方发送简历和招呼语'))


def test_click_exception_is_not_reported_as_success(monkeypatch):
    monkeypatch.setattr(apply, '_open_checked_job', lambda page, link: None)
    class Page:
        def get(self, link):
            pass
    monkeypatch.setattr(apply, '_captcha', lambda page: None)
    monkeypatch.setattr(apply, '_applied', lambda page: False)
    monkeypatch.setattr(apply, '_find', lambda page, name, timeout=0.3: (object(), 'x') if name == 'apply_button' else (None, ''))
    def fail_click(*args):
        raise RuntimeError('connection lost after click')
    monkeypatch.setattr(apply, '_click', fail_click)
    status, note = apply._deliver_one(Page(), {'link': 'x'}, {})
    assert status == 'unverified' and 'connection lost' in note


def test_unknown_chat_capability_still_checks_button(monkeypatch):
    monkeypatch.setattr(apply, '_open_checked_job', lambda page, link: None)
    calls = []
    class Page:
        def get(self, link):
            pass
    monkeypatch.setattr(apply, '_captcha', lambda page: None)
    monkeypatch.setattr(apply, '_applied', lambda page: False)
    monkeypatch.setattr(apply, '_find', lambda page, name, timeout=0.3: (object(), 'x') if name == 'chat_button' else (None, ''))
    monkeypatch.setattr(apply, '_click', lambda page, name: calls.append(name) or True)
    assert apply._deliver_one(Page(), {'link': 'x'}, {'can_chat': None})[0] == 'unverified'
    assert 'chat_button' in calls


def test_job_redirect_does_not_reach_any_action(monkeypatch):
    class Page:
        url = 'https://jobs.zhaopin.com/2.htm'
        def get(self, url):
            return True
    monkeypatch.setattr(apply, 'detect_login_state', lambda page: 'logged_in')
    with pytest.raises(ValueError, match='导航结果'):
        apply._deliver_one(Page(), {'link': jobs()[0]['link']}, jobs()[0])


def test_follow_up_sends_only_in_the_new_zhilian_im_tab(monkeypatch):
    typed = []
    sent = []
    editor = SimpleNamespace(states=SimpleNamespace(is_displayed=True),
                             input=lambda greeting, clear: typed.append(greeting))
    im = SimpleNamespace(url='https://i.zhaopin.com/im?source=job', ele=lambda *args, **kwargs: editor)
    tabs = {'old-im': SimpleNamespace(url='https://i.zhaopin.com/im'),
            'other': SimpleNamespace(url='https://example.org/im'), 'new-im': im}
    browser = SimpleNamespace(tab_ids=['job', 'old-im'])
    page = SimpleNamespace(url=jobs()[0]['link'], tab_id='job', browser=browser, get_tab=tabs.__getitem__)

    def click(target, name):
        if name == 'chat_continue' and target is page:
            browser.tab_ids.extend(['other', 'new-im'])
        else:
            assert target is im and name == 'send_button'
            sent.append(typed[-1])
        return True

    monkeypatch.setattr(apply, '_captcha', lambda page: None)
    monkeypatch.setattr(apply, '_click', click)
    monkeypatch.setattr(apply, 'detect_login_state', lambda page: 'logged_in')
    monkeypatch.setattr(apply, '_message_count', lambda page, greeting: sent.count(greeting))
    monkeypatch.setattr(apply.time, 'sleep', lambda seconds: None)

    status, _ = apply._follow_up(page, {'greeting': '熟悉接口测试。'}, '已确认投递')
    assert status == 'sent'
    assert typed == sent == ['熟悉接口测试。']


@pytest.mark.parametrize('new_tab', [False, True])
def test_follow_up_halts_on_security_redirect_before_im(monkeypatch, new_tab):
    challenge_url = 'https://i.zhaopin.com/security-check'
    browser = SimpleNamespace(tab_ids=['job'])
    challenge = SimpleNamespace(url=challenge_url)
    page = SimpleNamespace(url=jobs()[0]['link'], tab_id='job', browser=browser,
                           get_tab=lambda tab_id: challenge)

    def click(target, name):
        assert target is page and name == 'chat_continue'
        if new_tab:
            browser.tab_ids.append('challenge')
        else:
            page.url = challenge_url
        return True

    monkeypatch.setattr(apply, '_click', click)
    monkeypatch.setattr(apply, '_captcha', lambda page: None)
    monkeypatch.setattr(apply, 'detect_login_state',
                        lambda target: 'captcha' if target.url == challenge_url else 'logged_in')
    clock = iter((0, 0, 20))
    monkeypatch.setattr(apply.time, 'monotonic', lambda: next(clock))
    monkeypatch.setattr(apply.time, 'sleep', lambda seconds: None)

    with pytest.raises(apply.FollowUpBlocked, match='已确认投递'):
        apply._follow_up(page, {'greeting': '熟悉接口测试。'}, '已确认投递')


def test_true_send_requires_job_binding_for_legacy_greeting(run):
    path = run / 'materials/greeting_1_旧岗位.txt'
    path.write_text('这是旧岗位文案', encoding='utf-8')
    with pytest.raises(ValueError, match='唯一岗位身份'):
        apply.build_plan(run, jobs(), [1], '', False, require_identity=True)


def test_follow_up_block_keeps_application_result_and_halts_batch(run, monkeypatch):
    from zhilian import auth

    data = jobs()
    candidates = Path(paths.qualified_jobs_path(run))
    candidates.write_text(json.dumps(data), encoding='utf-8')
    plan = apply.build_plan(run, data, [1, 2], '', False, shared_greeting='熟悉接口测试。')
    seen = []
    page = SimpleNamespace(get=lambda url: True, quit=lambda: None)

    def deliver(page, item, job):
        seen.append(item['index'])
        raise apply.FollowUpBlocked('申请已确认，后续沟通遇到安全验证')

    monkeypatch.setattr(auth, 'open_browser', lambda *args, **kwargs: page)
    monkeypatch.setattr(apply, 'detect_login_state', lambda page: 'logged_in')
    monkeypatch.setattr(apply, '_deliver_one', deliver)
    monkeypatch.setattr(apply.time, 'sleep', lambda seconds: None)

    assert apply._execute(plan, data, run, True, candidate_digest=apply.file_digest(candidates)) == 4
    assert seen == [1]
    assert [row['status'] for row in apply_guard.load_ledger()['entries']] == ['applied']
    log = json.loads(Path(paths.apply_log_path(run)).read_text(encoding='utf-8'))
    assert [row['status'] for row in log] == ['applied', 'skipped']


def test_legacy_folder_is_not_read_as_confirmed_material(run):
    folder = run / 'deliver/#1-旧公司-旧岗位'
    folder.mkdir()
    (folder / '岗位信息+招呼语.md').write_text('## 招呼语\n旧岗位专用内容', encoding='utf-8')
    plan = apply.build_plan(run, jobs(), [1], '', False, require_identity=True)
    assert plan[0]['skip'] and not plan[0]['greeting']


def test_preflight_collects_material_errors_and_never_delivers(run, monkeypatch, capsys):
    from deliver.material_index import mark_generated_file, material_revision, resume_revision
    from utils.log import write_json
    from utils.check_run import main as check_log

    data = jobs()
    write_json(run / 'state/qualified_jobs.json', data)
    write_json(run / 'state/profile.json', {'skills': ['SQL']})
    for index, job in enumerate(data, 1):
        greeting = run / f'materials/greeting_{index}_测试.txt'
        greeting.write_text('负责销售分析和报表整理。', encoding='utf-8')
        mark_generated_file(greeting, job)
    monkeypatch.setattr(apply, '_execute', lambda *a, **k: pytest.fail('预检不能执行投递'))
    args = [str(run), '--check', '--no-image']
    assert apply.main(args) == 1
    output = capsys.readouterr().out
    assert '#1 后端开发' in output and '#2 测试开发' in output and '材料错误 2 个岗位' in output
    for index, job in enumerate(data, 1):
        mark_generated_file(run / f'materials/greeting_{index}_测试.txt', job,
                            input_revision=material_revision(job, resume_revision(run)))
    assert apply.main(args) == 0
    assert '可执行 2 条' in capsys.readouterr().out
    assert not Path(paths.sent_ledger_path()).exists()
    assert check_log(['--run-dir', str(run)]) == 0
    assert json.loads(capsys.readouterr().out)['invocations'][0]['steps'][0]['stage'] == 'preflight'
    apply_guard.record_sent(data[0]['link'], data[0]['company'], data[0]['title'], '')
    assert apply.main(args) == 0
    assert '可执行 1 条，台账跳过 1 条' in capsys.readouterr().out
    assert apply.main([*args, '--only', '1']) == 1
    assert len(apply_guard.load_ledger()['entries']) == 1


def test_preflight_cannot_be_combined_with_live_delivery(run):
    with pytest.raises(SystemExit) as error:
        apply.main([str(run), '--check', '--yes'])
    assert error.value.code == 2
