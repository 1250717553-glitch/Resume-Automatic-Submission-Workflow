# -*- coding: utf-8 -*-
"""投递主循环（技能库自包含版）

用法：
    python deliver_loop.py --repo D:/投递简历/boss-crawler-skill \
                           --run  <run_dir> \
                           --batch batch.json \
                           --target 20

依赖同目录的 experience_router.py 与 apply_guard.py。
"""
import sys, os, json, time, random, re, argparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--repo', required=True, help='boss-crawler-skill 仓库根目录')
    ap.add_argument('--run', required=True, help='运行目录（含 state/profile.json）')
    ap.add_argument('--batch', required=True, help='待投岗位 JSON 列表')
    ap.add_argument('--target', type=int, default=20, help='本轮目标家数')
    ap.add_argument('--interval', type=int, default=90, help='每家人间间隔（秒）')
    ap.add_argument('--log', default='', help='日志路径')
    args = ap.parse_args()

    repo = args.repo.replace('/', os.sep)
    sys.path.insert(0, os.path.join(repo, 'scripts'))
    sys.path.insert(0, os.path.join(repo, 'scripts', 'deliver'))

    from DrissionPage import ChromiumPage, ChromiumOptions
    from llm.client import chat
    from resume_matcher.prompts import get_greeting_prompt
    from apply_guard import should_skip, record_sent, validate_greeting, fix_greeting
    from experience_router import (route_experience, get_route_hint,
                                   check_route_compliance, scrub_forbidden)
    from screening_rules import screen_job

    # ── 反诈筛查 + JD 语料落盘（离线分析用）──
    SCREEN_DIR = os.path.join(repo, 'assets', 'screening')
    os.makedirs(SCREEN_DIR, exist_ok=True)
    _today = __import__('time').strftime('%Y%m%d')
    CORPUS = os.path.join(SCREEN_DIR, 'jd_corpus_%s.jsonl' % _today)
    BLOCKED = os.path.join(SCREEN_DIR, 'blocked_jobs_log.json')

    def _log_corpus(job, verdict, hit=None):
        rec = {
            'link': job.get('link', ''), 'company': job.get('公司', ''),
            'position': job.get('职位', ''), 'salary': job.get('薪资', ''),
            'experience': job.get('经验', ''),
            'jd': str(job.get('岗位要求和职责', ''))[:3000],
            'verdict': verdict,
            'hit_card': (hit or {}).get('card', ''),
            'hit_evidence': (hit or {}).get('evidence', ''),
            'screened_at': __import__('time').strftime('%Y-%m-%d %H:%M:%S'),
        }
        with open(CORPUS, 'a', encoding='utf-8') as f:
            f.write(json.dumps(rec, ensure_ascii=False) + chr(10))

    def _log_blocked(job, hit):
        data = []
        if os.path.isfile(BLOCKED):
            try:
                data = json.load(open(BLOCKED, encoding='utf-8'))
            except Exception:
                data = []
        data.append({
            'company': job.get('公司', ''), 'position': job.get('职位', ''),
            'link': job.get('link', ''), 'card': hit.get('card', ''),
            'card_name': hit.get('name', ''), 'evidence': hit.get('evidence', ''),
            'blocked_at': __import__('time').strftime('%Y-%m-%d %H:%M:%S'),
        })
        with open(BLOCKED, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    run = args.run.replace('/', os.sep)
    LOG = args.log or os.path.join(repo, 'assets', 'deliver_loop.log')

    def log(m):
        with open(LOG, 'a', encoding='utf-8') as f:
            f.write(m + chr(10))
        print(m, flush=True)

    open(LOG, 'w', encoding='utf-8').write('')

    resume = open(os.path.join(run, 'state', 'resume_text.txt'), encoding='utf-8').read()
    prof = json.load(open(os.path.join(run, 'state', 'profile.json'), encoding='utf-8'))
    av = ((prof.get('basic_info') or {}).get('availability') or {})
    # 用户要求：招呼语不写就业类型/到岗时间，这里恒传空
    avail_txt = ''

    co = ChromiumOptions().set_local_port(9222)
    dp = ChromiumPage(addr_or_opts=co)
    tid_path = os.path.join(repo, 'assets', '.tabid')
    tid = open(tid_path).read().strip() if os.path.isfile(tid_path) else ''
    tab = dp.get_tab(tid) if (tid and tid in dp.tab_ids) else dp.latest_tab

    def J(s, *a):
        return tab.run_js(s % tuple(json.dumps(x) for x in a)) if a else tab.run_js(s)

    cand = json.load(open(args.batch, encoding='utf-8'))
    ok = fails = 0
    log('候选 %d | 目标 %d | 间隔 %ds' % (len(cand), args.target, args.interval))

    for job in cand:
        if ok >= args.target:
            break
        c = str(job.get('公司', ''))
        p = str(job.get('职位', ''))
        link = job.get('link', '')
        jd = str(job.get('岗位要求和职责', ''))[:900]

        # ── 第 1 层：反诈硬规则筛查（零成本、毫秒级）──
        blocked, hit = screen_job(job)
        if blocked:
            _log_blocked(job, hit)
            _log_corpus(job, 'block', hit)
            log('[拦截] %s - %s：%s | %s' % (c[:16], hit.get('card', ''),
                                           hit.get('name', ''), hit.get('evidence', '')[:30]))
            continue
        _log_corpus(job, 'pass')

        skip, why = should_skip(link, c)
        if skip:
            log('[跳过] %s - %s' % (c[:18], why[:35]))
            continue

        route = route_experience(c, p, jd)
        log('')
        log('[%d] %s · %s  [路由=%s]' % (ok + 1, c[:20], p[:20], route))

        try:
            prompt = get_greeting_prompt(job, resume[:4000], '（规则匹配）', avail_txt)
            prompt += chr(10) + chr(10) + get_route_hint(route)
            g = ' '.join(str(chat(prompt, system='你是求职者本人。', stage='greeting')).split())
        except Exception as e:
            log('  X 生成失败 %s' % str(e)[:60])
            fails += 1
            if fails >= 3:
                log('  连续失败3次，停止'); break
            continue

        # 后置校验：通用规则 + 路由合规
        valid, probs2, _w = validate_greeting(g, resume, '', jd)
        route_probs = check_route_compliance(g, route)
        if not valid or route_probs:
            g2 = scrub_forbidden(fix_greeting(g), route)
            v2, p2b, _w2 = validate_greeting(g2, resume, '', jd)
            rp2 = check_route_compliance(g2, route)
            if v2 and not rp2:
                g = g2
                log('  修复后通过')
            else:
                log('  校验不过：%s' % ('；'.join((probs2 + route_probs + p2b + rp2))[:70]))
                fails += 1
                if fails >= 3:
                    log('  连续失败3次，停止'); break
                continue

        log('  前15字：%s' % g[:15])
        log('  全文：%s' % g)

        try:
            tab.get(link)
            time.sleep(4)
            el = tab.ele('css:a.btn-startchat', timeout=5)
            if not el:
                log('  [跳过] 无沟通按钮（已下架/不招）')
                _log_corpus(job, 'no_button')
                continue
            _btn = (el.text or '').strip()
            if '继续' in _btn:
                # 「继续沟通」= 建过会话。要区分两种情况：
                #   聊天记录为空  → 其实没发过消息，可补发
                #   聊天记录有内容 → 真的发过，跳过
                el.click()
                time.sleep(3)
                _rec = J("return (function(){var r=document.querySelector('.chat-record'); return r?(r.innerText||'').trim().length:-1;})()")
                try:
                    _rec = int(_rec)
                except Exception:
                    _rec = -1
                if _rec > 10:
                    log('  [跳过] 有历史消息(%d字)，不重复打扰' % _rec)
                    _log_corpus(job, 'already_contacted')
                    record_sent(link, c, p, '（已沟通有消息，未重发）', status='sent', note='continue_chat_btn')
                    continue
                if not J("return document.querySelectorAll('div.chat-input[contenteditable]').length"):
                    log('  [跳过] 聊天页输入框未就绪')
                    continue
                log('  [补发] 会话已建但无消息，直接发送定制招呼语')
                got = 'chat_input'
            else:
                el.click()
                got = False
                for _ in range(10):
                    time.sleep(1.2)
                    if J("return document.querySelectorAll('textarea.input-area').length"):
                        got = True
                        break
            if not got:
                # 两种情况都会跳转 /web/geek/chat，靠聊天记录长度区分：
                #   有记录 = BOSS 自动发送了默认招呼语
                #   空记录 = 没配默认招呼语，可直接输入定制内容
                cur = (tab.url or '')
                if '/web/geek/chat' in cur:
                    chat_ready = False
                    for _ in range(10):
                        time.sleep(1.2)
                        if J("return document.querySelectorAll('div.chat-input[contenteditable]').length"):
                            chat_ready = True
                            break
                    if not chat_ready:
                        log('  X 聊天页输入框未就绪'); fails += 1
                        if fails >= 3: break
                        continue
                    rec_len = J("""return (function(){
                        var r=document.querySelector('.chat-record');
                        return r ? (r.innerText||'').trim().length : 0;
                    })()""")
                    try:
                        rec_len = int(rec_len or 0)
                    except Exception:
                        rec_len = 0
                    if rec_len > 10:
                        log('  [自动发送] 聊天记录已有内容(%d字) → BOSS 已发默认招呼语，记入台账' % rec_len)
                        _log_corpus(job, 'auto_sent_default')
                        record_sent(link, c, p, '（BOSS自动发送默认招呼语）',
                                    status='sent', note='auto_default_greeting')
                        fails = 0
                        continue
                    log('  [聊天页] 记录为空，可输入定制内容')
                    got = 'chat_input'
                else:
                    log('  X 弹窗未出现'); fails += 1
                    if fails >= 3:
                        break
                    continue
            time.sleep(0.6)
            if got == 'chat_input':
                # 聊天页：contenteditable 输入 + 回车发送
                w = J("""return (function(t){
                    var e=document.querySelector('div.chat-input[contenteditable]');
                    if(!e) return 0;
                    e.focus(); e.innerText = t;
                    e.dispatchEvent(new InputEvent('input',{bubbles:true}));
                    return (e.innerText||'').length;
                })(%s)""", g)
                if not w or w == 0:
                    log('  X 聊天页写入失败'); fails += 1; continue
                time.sleep(1.2)
                J("""return (function(){
                    var e=document.querySelector('div.chat-input[contenteditable]');
                    if(e){
                        e.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',keyCode:13,which:13,bubbles:true}));
                        e.dispatchEvent(new KeyboardEvent('keyup',{key:'Enter',keyCode:13,which:13,bubbles:true}));
                    }
                    var b=document.querySelector('button.btn-send');
                    if(b && String(b.className).indexOf('disable')<0){ b.click(); }
                    return 'ok';
                })()""")
                time.sleep(3)
            else:
                # 弹窗：textarea 输入 + send-message 点击
                w = J("""return (function(t){var e=document.querySelector('textarea.input-area');if(!e)return 0;var st=Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype,'value').set;st.call(e,t);e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));return e.value.length;})(%s)""", g)
                if not w or w == 0:
                    log('  X 写入失败'); fails += 1
                    continue
                time.sleep(1)
                J("""return (function(){var b=document.querySelector('.send-message');if(b&&String(b.className).indexOf('disable')<0){b.click();return 'ok';}return 'no';})()""")
                time.sleep(2.5)
            v = J("""return (function(p){return (document.body.innerText||'').indexOf(p)>=0?'V':'N';})(%s)""", g[:14])
            if v == 'V':
                ok += 1
                fails = 0
                record_sent(link, c, p, g)
                log('  OK 已发送 | %d/%d' % (ok, args.target))
            else:
                log('  未确认送达'); fails += 1
        except Exception as e:
            log('  X %s' % str(e)[:50])
            fails += 1

        time.sleep(args.interval)

    log('')
    log('=== 完成 %d 家 ===' % ok)


if __name__ == '__main__':
    main()
