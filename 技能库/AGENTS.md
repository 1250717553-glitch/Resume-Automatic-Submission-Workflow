# AGENTS.md — 每次运行本 skill 必须遵守

> **读我，然后照做。** 这是强制性的运行契约，不是参考文档。

---

## 0. 状态行（每次工具调用前必须输出）

**在每次调用工具之前**，先输出一行状态清单，格式固定：

```
[投递状态] 关键词：<本次关键词> | 计划：<N>家 | 已投：<M>家 | 当前：<第K家 公司名>
```

示例：
```
[投递状态] 关键词：AI产品经理/产品助理 | 计划：20家 | 已投：35家 | 当前：第1家 字节跳动
```

要求：
- 数字必须从 `assets/sent_ledger.json` 实时读取，不许凭记忆
- 「已投」= 台账里 status 为 applied/sent 的条目数
- 不输出这行就调用工具 = 违反契约

---

## 1. 运行前必读（每次，无例外）

按顺序读：

1. **`PITFALLS.md`** — 已踩过的坑，先扫一遍
2. **`SKILL.md`** — 四阶段流程与选择器对照
3. **`scripts/prompts/greeting.st`** — 招呼语规则的**唯一来源**，不许自己写 prompt

---

## 2. 招呼语必须走 skill 官方链路

```python
# 正确：调用 skill 自己的提示词组装
from resume_matcher.prompts import get_greeting_prompt
prompt = get_greeting_prompt(job, resume, match_reasons, availability)

# 错误：自己拼 prompt（禁止）
```

**理由**：`prompts.py:73` 明令「规则本体在 greeting.st，不要在调用处复述」。

---

## 3. 投递前必须过三道闸门

```python
from apply_guard import should_skip, validate_greeting, record_sent

# 闸门 1：防重复
skip, why = should_skip(link, company)
if skip: 跳过，不计数

# 闸门 2：招呼语校验
ok, problems, warnings = validate_greeting(greeting, resume_text)
if not ok: 重写一次 -> 仍不通过则跳过并记录

# 闸门 3：投递后必须写台账
record_sent(link, company, position, greeting, status='applied')
```

**不写台账 = 下次必然重复投递。**

---

## 4. 浏览器控制铁律

| # | 规则 | 原因 |
|---|---|---|
| 1 | 启动必须带防节流参数 | 最小化后仍能操作 |
| 2 | **锁定自己的标签页 ID**，不用 `latest_tab` | 用户开新页面会导致操作错标签 |
| 3 | 绝不 `Stop-Process -Force` | cookie 不落盘，登录态丢失 |
| 4 | 投完不 `dp.quit()` | 下次复用登录态 |
| 5 | 用 `--user-data-dir` 独立 profile | 不污染日常浏览器 |

**防节流启动参数**：
```
--disable-backgrounding-occluded-windows
--disable-renderer-backgrounding
--disable-background-timer-throttling
--remote-debugging-port=9222
```

---

## 5. 投递节奏（逐个，不是批量）

```
for each 岗位:
    闸门检查 -> 投递 -> 写台账 -> sleep(90秒) -> 下一个
```

- **间隔：90 秒**（可用 `--interval` 覆盖）
- **单轮上限：20 家**
- **连续失败 3 次 -> 立即停止**
- **出现「安全验证」-> 立即停止，等 2-4 小时**

---

## 6. 运行后必做

1. 追加 `_tmp/run_live.log`
2. 遇到 `PITFALLS.md` 里没有的新坑 -> 立即追加（现象/根因/解法/自检）
3. 报告格式：

```
投递数量：本轮 N 家 / 累计 M 家
岗位清单：公司 · 岗位 · 招呼语前 15 字
失败项：公司 · 原因
新增坑位：N 条
```

**不许只回「已完成」。**

---

## 7. 失败分支

| 情况 | 动作 |
|---|---|
| 连续 3 家失败 | 停止，报告，写 PITFALLS |
| 安全验证 | 停止，告知等 2-4 小时 |
| 登录态丢失 | 弹窗扫码，**不 kill 浏览器** |
| 岗位 404 | 跳过，不计失败 |
| 弹窗未出现 | 重试 1 次，仍失败跳过 |
| 招呼语校验不通过 | 重写 1 次 -> 仍失败跳过并记入台账（status=rejected） |


---

# 2026-11-29 追加契约

## 状态行（每次调用工具前必输出，无例外）

```
[投递状态] 关键词：<本次关键词列表> | 计划：<N>家 | 已投：<M>家 | 当前：第<X>家 <公司名>
```

**没有这一行就开始执行 = 违反契约。**

## 三道闸门（顺序不可颠倒）

1. **防重复** `should_skip(link, company)` → True 则跳过，不计数
2. **招呼语校验** `validate_greeting(greeting, resume)` → 不过先 `fix_greeting` 重试一次，仍不过则跳过
3. **写台账** `record_sent(...)` → 投递成功后立即写，不能等到批次结束

## 硬性禁令（新增）

| # | 禁止 | 原因 |
|---|---|---|
| 9 | 自己写招呼语 prompt | 必须用 `get_greeting_prompt()`，规则唯一来源是 `greeting.st` |
| 10 | 手改 `profile.json` 的 availability | 必须用 `set_availability.py` |
| 11 | 投递前不查台账 | 会重复骚扰同一家 HR |
| 12 | 投递后不写台账 | 下次必然重复 |
| 13 | 用 `dp.latest_tab` | 用户开新标签时会操作错页，必须 `dp.get_tab(tab_id)` |
| 14 | 窗口最小化就以为会失败 | 已加防节流参数，最小化可正常操作 |

## 批次策略（新增）

- **15 个一批**，投完再爬下一批
- 不用「先爬 100 个再统一投」（失效率 30%）
- 不用「抓一个投一个」（省不了请求，密度反而翻倍）

## 节奏（新增）

- 每投 1 家 → `sleep(90)`
- 连续失败 3 次 → 停止并报告
- 遇「安全验证」→ 立即停止，等 2-4 小时
- 单轮上限 20 家

## 定期自检（每天首次运行必做）

```bash
python apply_guard.py ledger        # 台账条目数应与实际投递数一致
curl -s http://127.0.0.1:9222/json/version   # 浏览器在线
```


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

# 🔴 遇错先查指南（强制执行，每次运行）

## 出问题时，按这个顺序做，不许跳过

```
① 报错/异常出现
    ↓
② 【先查 PITFALLS.md】grep 关键词
    ↓
   ├─ 查到 → 直接用里面的「解法」，不要自己重新想
   └─ 没查到 ↓
③ 自己排查解决
    ↓
④ 【解决后立刻写回 PITFALLS.md】
    格式：## [YYYY-MM-DD] 坑标题 / 现象 / 根因 / 解法 / 自检
    ↓
⑤ 如果是通用规则（不是一次性问题），同步写进 SKILL.md
```

## 查指南的命令

```bash
cd ~/.dsh/skills/job-apply-pipeline

# 按关键词查
grep -n -A 8 "输入框未就绪\|弹窗未出现\|超时\|登录" PITFALLS.md

# 看全部条目标题
grep -n "^## \[" PITFALLS.md

# 看某一条完整内容
sed -n '/## \[2026-11-30\] 聊天页点会话/,/^---/p' PITFALLS.md
```

## 当前已记录的 23 条坑（按主题索引）

| 主题 | 关键词 |
|---|---|
| **DOM 选择器** | chat-input / textarea.input-area / btn-send / 真实鼠标 |
| **登录态** | cookie / 强杀 / Profile 锁定 / session 踢出 |
| **投递判定** | 三种行为 / auto_default / continue_chat / chat-record |
| **防重复** | 台账 / void / 三重判定 / 聊天记录为准 |
| **爬取** | jobType 逗号 / 岗位下架 / 404 |
| **招呼语** | 反问句 / 编造数字 / 您好开头 / 专业名 / 就业类型 |
| **API** | 端点换用 / model_not_found / reasoning_content 空 |
| **节奏** | 批量失效 / 多标签干扰 / 风控验证 |

## 写新坑的格式（严格照抄）

```markdown
## [YYYY-MM-DD] 坑标题（一句话说清是什么问题）

**现象**：（看到的报错原文、日志、页面表现，原样贴）

**根因**：（定位到的具体代码行 / DOM 结构 / 接口行为）

**解法**：（可复制的代码或命令）

**自检**：（验证是否真解决的具体命令/JS）
```

**判据**：如果这条坑下次还可能遇到，就必须写；如果是一次性环境问题（比如某天网络坏了），不写。

## 已有的自动记录钩子

`log_pitfalls.py` 可以从运行日志自动提取异常、去重、追加到 PITFALLS.md：

```bash
python ~/.dsh/skills/job-apply-pipeline/log_pitfalls.py <运行日志路径>
```

它只写「现象」，根因和解法留「（待补）」，需要人工或 AI 后续补全。

---

# 🔴 铁律：说过「已记录」就必须真的记录（2026-11-30 教训）

## 背景：我犯过的错

本次会话中，我多次口头声称「已写入 PITFALLS.md」，但实际有几次**根本没写**，是被用户用 grep 抓出来的。

## 强制自检（每次说「已记录」前必须做）

```bash
grep -c "关键词" PITFALLS.md
# 输出 0 = 没写进去，立刻补写
```

## 三条不许

| # | 不许 |
|---|---|
| 1 | **不许说「已记录」而实际没写** |
| 2 | **不许说「已同步」而不校验** |
| 3 | **不许说「已完成」而不贴证据** |

**没有证据的完成声明 = 撒谎。**

---

# 🔴 双端同步规则（2026-11-30 起）

| 位置 | 用途 |
|---|---|
| `C:\Users\<你的用户名>\.dsh\skills\job-apply-pipeline\` | DSH 技能加载（系统读这里） |
| `D:\投递简历\job-apply-pipeline\` | 用户工作副本（用户查看/编辑） |

## 每次修改后必须同步

```bash
SRC="/c/Users/<你的用户名>/.dsh/skills/job-apply-pipeline"
DST="/d/投递简历/job-apply-pipeline"
cp -r "$SRC"/* "$DST"/
diff -q "$SRC/SKILL.md" "$DST/SKILL.md" && echo OK
```

**判据**：`diff` 无输出才算同步成功。

---

# 📊 投递数据口径（统一叫法）

| 叫法 | 含义 |
|---|---|
| **历史投递** | 台账中 sent_at 早于今天的记录 |
| **今日投递** | 台账中 sent_at 是今天的记录 |
| **假空会话** | 列表显示「正在与BossXX沟通」但右侧实际有消息 |

**当前（2026-11-30 20:35）**：历史投递 58 条 ｜ 今日投递 77 条 ｜ 台账合计 135 条
