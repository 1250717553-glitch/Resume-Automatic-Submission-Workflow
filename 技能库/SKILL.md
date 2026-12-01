---
name: job-apply-pipeline
description: "BOSS直聘求职投递全流程 skill：选岗位→筛选评估→生成招呼语→自动投递→跟进记录。基于真实跑通的浏览器自动化流程，含可复用的 DOM 选择器、逐岗投递脚本、避坑指南自动沉淀机制。触发关键词：投递简历、自动投递、打招呼语、BOSS直聘投递、海投、求职自动化、job-apply。"
agent_created: true
---

# job-apply-pipeline — 求职投递全流程

## 触发条件

用户提到以下任一意图时加载本 skill：
- 「帮我投简历」「自动投递」「海投」「批量打招呼」
- 「BOSS直聘上发招呼语」「筛选岗位然后投」
- 需要对已爬取的岗位池执行投递

## 前置检查（每次运行必做，缺一不可）

| 检查项 | 命令 / 方法 | 不通过怎么办 |
|---|---|---|
| 浏览器已启动且带调试端口 | `curl -s http://127.0.0.1:9222/json/version` | 用 `--remote-debugging-port=9222 --user-data-dir=<profile>` 启动 |
| 已登录 | 页面上有 `[ka="header-username"]` 且文本非空 | 弹窗让用户扫码，**不要强杀浏览器** |
| 岗位池非空 | `state/qualified_jobs.json` 或 `_tmp/pick.json` | 先跑爬取阶段 |
| LLM 可用 | `scripts/utils/llm_check.py --no-call` 退出码 0 | 让用户填 api_key |

> ⚠️ **绝对不能做的三件事**：
> 1. `dp.quit()` 后立刻重启浏览器 → cookie 来不及落盘，登录态丢失
> 2. `Stop-Process -Force` 强杀 Chrome → 同上
> 3. 用 `--headless` 首次运行 → 无法扫码，卡死在登录检测

## 阶段 1：选岗位与筛选

### 输入
- 简历（`.md` / `.pdf`）或已解析的 `profile.json`
- 关键词（从简历求职意向提取）
- 城市、经验档、学历档

### 操作步骤

```bash
# 1. 爬取（注意 job_type 只能单值，逗号会返回 0 条）
python scripts/stages/boss_post_interactive.py \
  -m custom -p "AI产品经理,产品助理" -c 全国 -n 15 \
  -j 全职 -e 在校生,应届生 -deg 硕士,本科 -d -y
```

### 判断标准

**规则分不可信，必须用 deep 模式复核。** 实测：规则分把「中医医生助理」「服装设计」打到 55 分，与真实的 AI 产品岗只差 2 分。

```bash
python scripts/pipeline.py --run-dir <RD> --from match --match-mode deep --top-n 20
```

### 人工二次筛选（脚本做不到）

按职位名做白名单/黑名单：

```python
GOOD = ['产品经理','产品助理','产品专员','解决方案','产品运营','储备PM','AI产品']
BAD  = ['老师','医生','翻译','机械','服装','采购','投资','物流','标注',
        '猎头','销售','客服','顾问','商务','测试开发','研发工程师',
        '剧','漫剧','美发','外贸','亚马逊','管培生']
```

### 产出
`_tmp/pick.json` — 待投岗位列表

### ⚠️ 坑位
- **岗位会下架**：爬取到投递间隔超过 1 小时，链接可能返回 `{"error_msg":"404 Route Not Found"}`。投前先检查按钮是否存在。
- **job_type 逗号 = 0 结果**：`jobType=1901,1902` 返回空，`jobType=1901` 正常。

## 阶段 2：生成招呼语

### 输入
- 简历要点（`state/resume_text.txt` 前 2500 字）
- 每个岗位的 JD（`岗位要求和职责` 字段）

### 生成逻辑（关键：先分析再写）

调用 LLM 前，必须先提取：
1. 该公司**具体在做什么**（从 JD 第一段取，不是行业标签）
2. JD 里**最难的 1 个要求**（通常是"把模糊需求拆成可落地口径"这类）
3. 简历里**最对得上的 1 个项目**

### 模板（已修正，勿用带反问的旧版）

```
简历要点：{resume}

目标岗位：{position}（{salary}，{city}，经验要求：{exp}）
岗位JD：{jd}

写一条开场招呼语：
1. 100-140 字，一段话不分行
2. 开头直接点名这家公司在做的事（从 JD 里取），证明你读过
3. 中间用 1 个最相关的项目，说人话，最多出现 2 个专业词
4. 结尾明确请求：方便的话看下我的简历 / 约个时间聊聊
5. 【禁止】任何反问句、"请教"、"想问问"、"不知道贵司…"这类句式
6. 只输出正文
```

### 输出前自检清单

| 检查项 | 不合格就重写 |
|---|---|
| 是否有问号 `?` 或「请教」「想问问」 | ❌ 有就重写 |
| 字数是否 ≤ 140 | ❌ 超了就压 |
| 开头是否点名该公司具体业务 | ❌ 是"您好我是XX届"就重写 |
| 前 15 字能否让 HR 判断相关性 | ❌ 前 15 字是寒暄就重写 |
| 专业术语数量 | ❌ 超过 2 个就换成人话 |

> **前 15 字最关键**：BOSS 消息列表只显示前 15 字。

### 产出
`materials/greeting_{i}_{公司}.txt` 或 `deliver/#i-公司-岗位/岗位信息+招呼语.md`

## 阶段 3：投递（唯一跑通的路径）

### 核心发现：点「立即沟通」弹的是**弹窗**，不是新页面

```
岗位页 a.btn-startchat
  ├── 真实鼠标点击 (el.click())
  │     └── 弹出对话框 → textarea.input-area + div.send-message   ✅ 正确
  └── JS .click() 或 get(redirect-url)
        └── 跳到 /web/geek/chat → 输入框不渲染                    ❌ 错误
```

### 选择器对照表

| 用途 | 正确选择器 | 错误选择器（仓库自带） |
|---|---|---|
| 聊天输入框 | `textarea.input-area`（弹窗） | `#chat-input` / `div.chat-input` |
| 发送按钮 | `div.send-message`（有 `disable` class 时不可点） | `button[type='send']` |
| 立即沟通 | `a.btn-startchat` | — |
| 登录判定 | `[ka="header-username"]` | — |

### 单岗投递脚本骨架

```python
tab.get(job['link']); time.sleep(4)
el = tab.ele('css:a.btn-startchat', timeout=5)
if not el: skip('岗位已下架')
el.click()                                    # 必须真实鼠标
for _ in range(10):                           # 等弹窗
    time.sleep(1.2)
    if tab.run_js("return document.querySelectorAll('textarea.input-area').length"): break
# 用原生 setter 写入，否则 React 不认
tab.run_js("""(function(t){
  var e=document.querySelector('textarea.input-area');
  var st=Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype,'value').set;
  st.call(e,t);
  e.dispatchEvent(new Event('input',{bubbles:true}));
  e.dispatchEvent(new Event('change',{bubbles:true}));
})(%s)""" % json.dumps(greeting))
tab.run_js("document.querySelector('.send-message').click()")
# 回读校验
ok = tab.run_js("return document.body.innerText.indexOf(%s)>=0" % json.dumps(greeting[:14]))
```

### 节奏控制（防封号）

- 每岗之间 `sleep(4~6)`
- 单轮不超过 15 家
- 连续失败 3 次立即停止
- **不要在 2 小时内重复访问同一批岗位**

## 阶段 4：跟进与记录

### 每次运行必须记录

追加到 `PITFALLS.md`（见下）和 `_tmp/run_live.log`：

```
[序号] 公司 · 岗位
  招呼语 N 字
  发送=ok 校验=VERIFIED
  ✅ 成功 ｜ 本轮 N 家
```

### 验证投递是否真的送达

打开 `https://www.zhipin.com/web/geek/chat`，读左侧会话列表，每条带 `[送达]` 标记且显示招呼语前 15 字。

## 异常分支

| 异常 | 判断方法 | 处理 |
|---|---|---|
| 岗位已下架 | 页面 body 含 `404 Route Not Found` | 跳过，记入日志 |
| 无「立即沟通」按钮 | `a.btn-startchat` 不存在 | 跳过 |
| 弹窗未出现 | 10 次轮询后无 `textarea.input-area` | 重试 1 次，再失败就跳过 |
| 发送按钮 disabled | class 含 `disable` | 说明招呼语为空或超长，检查字数 |
| 触发安全验证 | body 含「安全验证」/「IP 地址可能存在异常」 | **立即停止**，等 2-4 小时 |
| 登录态丢失 | `[ka="header-username"]` 为空 | 弹窗扫码，**不要 kill 浏览器** |
| 聊天页 404 | `/web/geek/chat` 返回 JSON error | 重启浏览器（profile 已损坏） |

## 输出物清单

```
<run_dir>/
├── state/qualified_jobs.json     岗位池
├── state/apply_log.json          投递记录
├── materials/greeting_*.txt      招呼语
└── deliver/#N-公司-岗位/
    ├── 岗位信息+招呼语.md
    └── 优化建议.md
_tmp/
├── pick.json                     待投列表
├── run_live.log                  实时进度
└── PITFALLS.md                   避坑指南
```


---

# 运行契约（2026-11-29 定稿，优先于上方所有内容）

## 一、批次策略：小批次滚动（不用「先爬全部再统一投」）

```
爬 15 个 → 立刻投完这 15 个 → 再爬 15 个
```

**实测依据**：13:03 爬取、15:00 投递，8/46 岗位返回 `{"error_msg":"404 Route Not Found"}`——2 小时间隔失效约 30%。

**为什么不用「抓一个投一个」**：BOSS 搜索列表一次返回 15 条，抓一个仍要加载整页，省不了请求，反而让请求密度翻倍。

## 二、投递节奏：90 秒/家

- 每投完 1 家 → `sleep(90)`
- 连续失败 3 次 → 立即停止并报告
- 出现「安全验证」→ 立即停止，等 2-4 小时
- 单轮上限 20 家

## 三、三道闸门（缺一不可）

```python
from apply_guard import should_skip, validate_greeting, record_sent

# 闸门 1：防重复
skip, why = should_skip(link, company)
if skip: continue

# 闸门 2：招呼语校验
ok, problems, warns = validate_greeting(greeting, resume_text)
if not ok:
    greeting = fix_greeting(greeting)          # 先尝试修复
    ok, problems, _ = validate_greeting(greeting, resume_text)
    if not ok: continue                        # 仍不过就跳过

# 闸门 3：投递后必写台账
record_sent(link, company, position, greeting)
```

## 四、招呼语必须走 skill 的 prompt，不自己写

```python
from resume_matcher.prompts import get_greeting_prompt
prompt = get_greeting_prompt(job, resume, match_reasons, availability)
```

**规则唯一来源是 `scripts/prompts/greeting.st`**（前 15 字公式、校招不许提出勤、到岗信息不许编）。任何在调用处复述规则的做法都是错的。

## 五、到岗信息必须先问用户

```bash
python scripts/utils/read_thin.py <run_dir>/state/profile.json --kind profile
```

若 `basic_info.availability` 三项为 null → 一次 `AskUserQuestion` 问「可到岗 / 可实习时长 / 每周出勤」，拿到后用 `set_availability.py` 写回（**绝不手改 profile.json**）。

## 六、浏览器必须常驻

```bash
"/c/Program Files/Google/Chrome/Application/chrome.exe" \
  --remote-debugging-port=9222 \
  --user-data-dir="<skill>/assets/chrome_user_data" \
  --disable-backgrounding-occluded-windows \
  --disable-renderer-backgrounding \
  --disable-background-timer-throttling \
  --no-first-run --no-default-browser-check \
  "https://www.zhipin.com/" &
```

**防节流三参数的作用**：让窗口最小化或被遮挡时页面仍正常渲染，脚本照样能操作。

**锁定标签页**：启动后记录 `tab.tab_id`，之后每步 `dp.get_tab(tab_id)`，避免用户开新标签时误操作。

## 七、投递的 DOM 真相（仓库自带选择器全是错的）

| 用途 | ✅ 正确 | ❌ 仓库代码 |
|---|---|---|
| 聊天输入框 | `textarea.input-area` | `#chat-input` |
| 发送按钮 | `div.send-message`（class 含 `disable` 时不可点） | `button[type='send']` |
| 立即沟通 | `a.btn-startchat`，**必须真实鼠标 `el.click()`** | JS `.click()` 无效 |
| 登录判定 | `[ka="header-username"]` | — |

**关键**：点「立即沟通」后 1.5 秒内 **URL 不变** 且出现 `textarea.input-area` 才是成功。跳转到 `/web/geek/chat` 说明用错了方法。

## 八、关键词配置（2026-11-29 验证）

```
AI产品经理, AI产品, FDE, FDE工程师,
解决方案工程师, 售前工程师, 交付工程师,
产品规划, 需求分析
```

**注意**：
- `FDE` 单独用几乎 0 条（外企叫法），必须配 `FDE工程师` 和 `解决方案工程师`/`售前工程师`/`交付工程师`
- `商业化产品` 已弃用
- `job_type` 只能单值（`-j 全职`），逗号多值返回 0 条

## 九、状态行（每次调用工具前必须输出）

```
[投递状态] 关键词：<本次关键词> | 计划：<N>家 | 已投：<M>家 | 当前：第<X>家 <公司名>
```


---

# 固化记录（2026-11-29 19:50）

## 项目归属

本项目已完整下载到本地，可自由修改，**无需跟随上游更新**：

```
D:\投递简历\boss-crawler-skill\
  远程: https://github.com/zhansan379/boss-crawler-skill.git（仅作来源记录）
  分支: main
  基线提交: 122e6f6 (2026-09-05)
  本地修复提交: ab81409
```

**建议**：若不想被上游覆盖，执行 `git remote remove origin`。

## 一键启动

```bash
# 1. 启动浏览器（常驻，防节流）
"/c/Program Files/Google/Chrome/Application/chrome.exe" \
  --remote-debugging-port=9222 \
  --user-data-dir="<repo>/assets/chrome_user_data" \
  --disable-backgrounding-occluded-windows \
  --disable-renderer-backgrounding \
  --disable-background-timer-throttling \
  --no-first-run --no-default-browser-check \
  "https://www.zhipin.com/" &

# 2. 记录标签页 ID（多标签隔离）
python -c "
from DrissionPage import ChromiumPage, ChromiumOptions
dp = ChromiumPage(addr_or_opts=ChromiumOptions().set_local_port(9222))
open('<repo>/assets/.tabid','w').write(dp.latest_tab.tab_id)
"

# 3. 跑投递
python scripts/deliver_loop.py \
  --repo <repo> \
  --run  <repo>/assets/<run_dir> \
  --batch <batch.json> \
  --target 20 \
  --interval 90
```

## 核心模块（技能库自包含）

| 文件 | 职责 |
|---|---|
| `scripts/deliver_loop.py` | 主循环：路由 → 生成 → 三道闸门 → 投递 → 记账 |
| `scripts/experience_router.py` | **代码强制经历路由**，不让模型自己猜 |
| `scripts/apply_guard.py` | 防重复台账 + 招呼语校验 |

## 经历路由三层架构

```
第 1 层  代码判断（experience_router.route_experience）
          industrial / functional / software
              ↓
第 2 层  Prompt 隔离（get_route_hint）
          software 路由 → 提示词里删掉水厂经历，模型无米可炊
              ↓
第 3 层  后置校验（check_route_compliance）
          software 出现「水务/驻场」→ 打回重写
```

**判定优先级**：职能类 > 工业类 > 软件类
- 「职能/中后台/HR/财务/行政/采购」命中 → `functional`（用智能填报经历）
- 「制造/能源/装备/工厂/产线/重工」命中 → `industrial`（用水厂驻场经历）
- 都不命中 → `software`（严禁提水厂）

## 招呼语硬规则（用户明确定义）

前 15 字**禁止**：
- 客套词（您好/我是/我对贵司）
- 身份标签（2027届/硕士/本科/应届生）
- 专业名（土木水利/给排水）
- 就业类型（全职/兼职/实习/可实习X个月/每周X天）
- 学校名（南华大学）

术语全部白话化：
| 禁止 | 改成 |
|---|---|
| 加权判据 | 按几个维度打分 |
| 三档降级 | 拿不准的不做 |
| 单一事实源 | 数字都来自同一个出处 |
| 退出码闸门 | 必须通过的自动检查 |

## 网络容错

`scripts/llm/client.py` 已改：退避**保底 3 秒**（原 1-2 秒），配 `max_retries=1`。
端点抖动时快速失败跳过，不阻塞队列。

## 已知端点

| 端点 | 模型 | 状态 |
|---|---|---|
| `api.beichenapi.com/v1` | deepseek-v4.1-flash / deepseek-v4-pro | ✅ 当前使用 |
| `d1api.xin/v1` | glm-5.3 / glm-5.3-flash / kimi-k3.1-pro | ⚠️ 无 DeepSeek，且不稳定 |

**换端点后第一件事**：`curl -H "Authorization: Bearer $KEY" <base>/v1/models` 看真实模型清单。


---

# 「立即沟通」三态决策表（2026-11-30 定稿，最高优先级）

点击 `a.btn-startchat` 后**不要假设会弹窗**。按顺序判定：

```
① 按钮不存在           → 跳过（已下架/不招）
② 按钮文本含「继续」    → 跳过，记 note=continue_chat_btn（早已建会话，绝不重复打扰）
③ 点击后出现 textarea.input-area → mode='popup'      （老路径，少见）
④ 点击后跳转 /web/geek/chat：
     ├─ 等 div.chat-input[contenteditable] 就绪
     ├─ 读 .chat-record 文本长度
     │    ├─ >10  → 情况B：BOSS 已自动发默认招呼语 → 记 note=auto_default_greeting，不重发
     │    └─ =0   → 情况A：空会话，可输入定制内容 → mode='chat_input'
     └─ 10 次轮询仍不就绪 → 失败计数 +1
```

## 两种输入方式（选择器不同，混用必失败）

| mode | 输入框 | 写入 | 发送 |
|---|---|---|---|
| `popup` | `textarea.input-area` | 原生 value setter + `input`/`change` | `div.send-message` |
| `chat_input` | `div.chat-input[contenteditable]` | `el.focus(); el.innerText=txt;` + `InputEvent('input')` | `KeyboardEvent('Enter')` 或 `button.btn-send`（须先脱离 `disabled`） |

## 用户侧前置条件

**要让 AI 发 JD 定制内容，必须在 BOSS 设置中关闭「默认招呼语」。**
否则每次点「立即沟通」都走情况 B（BOSS 抢先发默认内容），定制内容插不进去。

## 台账 note 取值

| note | 含义 |
|---|---|
| `（空）` | 定制招呼语发送成功（greeting_len > 0） |
| `auto_default_greeting` | BOSS 自动发默认招呼语，未发定制 |
| `continue_chat_btn` | 早已建立会话，未重发 |
| `聊天记录导入` / `补录` | 历史数据回填 |

---

# 📜 阶段 5：会话巡检与补发（标准流程）

> **每次运行必做。目的是找出「点过立即沟通但一条消息都没发」的会话，补上定制招呼语。**

## 5.1 判定：怎么知道发没发

看会话列表的**预览文字**，不用点开：

| 预览文本 | 状态 | 动作 |
|---|---|---|
| `[送达] 招呼语前N字...` | 已发 | 跳过 |
| `[已读] 招呼语前N字...` | 已发且已读 | 跳过 |
| `您正在与BossXX沟通` | **未发** | ✅ 补发 |

## 5.2 扫描：必须滚动到底

```python
SCAN = ("return (function(){var out=[]; var seen={}; "
        "var es=document.querySelectorAll('li'); "
        "for(var i=0;i<es.length;i++){var e=es[i], r=e.getBoundingClientRect(); "
        "if(r.width<150||r.height<40||r.height>200) continue; "
        "var t=(e.innerText||'').split(String.fromCharCode(10)).join(' | ').trim(); "
        "if(t.length<8) continue; if(seen[t]) continue; seen[t]=1; out.push(t);} "
        "return JSON.stringify(out);})()")

SCROLL = ("return (function(){var e=document.querySelector('.user-list-content'); "
          "if(!e) return -1; e.scrollTop = e.scrollTop + 500; return e.scrollTop;})()")

# 回到顶部
tab.run_js("var e=document.querySelector('.user-list-content'); if(e) e.scrollTop=0;")
time.sleep(2)

items = {}
for _ in range(30):
    for t in json.loads(tab.run_js(SCAN)):
        items[t] = True
    if tab.run_js(SCROLL) == -1:
        break
    time.sleep(1.3)
```

| 参数 | 值 |
|---|---|
| 容器 | `.user-list-content` |
| 步长 | 500px |
| 等待 | 1.3s |
| 上限 | 30 次 |

**判据**：不滚动只能看到 40 个，滚动后能看到 144 个。**漏检率 72%**。

## 5.3 补发流程

```
① 逐个取出 NO_MSG 会话
② 从文本提取「时间 | 姓名+公司 | 您正在与Boss」
③ 用公司名反查岗位库 CSV，拿到 link / 职位 / JD
④ 生成招呼语（经历路由 + 三道校验 + API 重试3次）
⑤ 真实鼠标点击该会话（不是 JS click）
⑥ 等 3 秒，确认 div.chat-input[contenteditable] 存在
⑦ contenteditable 写入 → Enter → 回读校验
⑧ 成功才写台账 note='fill_scroll_scan'
⑨ 间隔 40-50 秒
```

## 5.4 常见失败与处理

| 失败 | 原因 | 处理 |
|---|---|---|
| 会话未找到 | 列表需滚动 | 脚本内边滚边找，最多 20 次 |
| 输入框未就绪 | 右侧未渲染 | 重试一次；仍失败则跳过 |
| 生成失败 | API 超时 | 重试 3 次，间隔 8 秒 |
| 岗位库未匹配 | 公司名对不上 | 记入 skip，人工补 |

## 5.5 验证

补发完成后重新扫一遍，NO_MSG 应为 0：

```python
no_msg = [t for t in items if '正在与Boss' in t and '[' not in t]
print('剩余未发:', len(no_msg))   # 期望 0
```
