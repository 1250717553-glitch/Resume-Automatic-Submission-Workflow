# 技能库说明

> 这是 `job-apply-pipeline` 技能包的公开版本，记录了 BOSS 直聘投递自动化的完整方法论与 28 条实战坑位。

---

## 一、这些文件是什么

| 文件 | 作用 | 建议读法 |
|---|---|---|
| **SKILL.md** | 完整流程方法论（5 个阶段） | 先读这个 |
| **AGENTS.md** | 运行契约 + 铁律 + 遇错先查指南 | 动手前读 |
| **PITFALLS.md** | 28 条实战坑位（现象/根因/解法/自检） | **遇错必查** |
| **EXPERIENCE.md** | 经验复盘 | 选读 |
| **GREETING_TEMPLATE.md** | 招呼语模板与禁用词表 | 改提示词前读 |
| `scripts/deliver_loop.py` | 投递主循环（三态判定 + 三道闸门）| 核心脚本 |
| `scripts/apply_guard.py` | 防重复台账 + 招呼语校验 | 核心脚本 |
| `scripts/experience_router.py` | 代码强制经历路由 | 核心脚本 |
| `log_pitfalls.py` | 从运行日志自动提取异常写入 PITFALLS | 可选 |
| `pitfall_ledger.json` | 已记录的坑位索引 | 可选 |
| `sent_ledger.sample.json` | 台账样例（不是真实数据）| 参考格式 |

---

## 二、怎么用（两种方式）

### 方式 A：作为 DSH 技能（推荐）

把整个 `技能库/` 目录复制到 DSH 的技能目录：

```bash
# Windows
xcopy 技能库 C:\Users\<你的用户名>\.dsh\skills\job-apply-pipeline\ /E /I

# macOS / Linux
cp -r 技能库 ~/.dsh/skills/job-apply-pipeline
```

之后在 DSH 里提到「投递简历」「自动投递」「打招呼语」会自动触发这个技能。

### 方式 B：直接跑脚本

```bash
cd 技能库
python scripts/deliver_loop.py \
  --repo  <你的 boss-crawler-skill 目录> \
  --run   <运行目录> \
  --batch <待投岗位 JSON> \
  --target 20 \
  --interval 90
```

**注意**：`--repo` 必须指向完整的主项目，因为脚本要从那里加载 `llm/client.py`、`resume_matcher/prompts.py`、`deliver/screening_rules.py`。

---

## 三、依赖关系

```
技能库/
├── apply_guard.py          ← 自包含，无外部依赖
├── experience_router.py    ← 自包含，无外部依赖
└── deliver_loop.py         ← 需要主项目的 4 个模块：
                              llm/client.py
                              resume_matcher/prompts.py
                              deliver/screening_rules.py
                              deliver/apply_guard.py（优先用主项目的版本）
```

---

## 四、28 条坑位速查（按主题）

| 主题 | 关键坑 |
|---|---|
| **DOM 选择器** | `textarea.input-area` 不是 `#chat-input`；`div.chat-input[contenteditable]` 是聊天页；点会话要用真实鼠标 + `scrollIntoView` |
| **投递三态** | 「立即沟通」有三种行为：弹窗 / 跳聊天页空记录 / 跳聊天页有记录 |
| **判断发没发** | 看列表预览文字：`[送达]` = 已发，`您正在与Boss沟通` = 未发 |
| **滚动扫全** | 会话列表必须滚动到底，只读首屏漏检率 72% |
| **防重复** | 台账 + 聊天记录双重校验；同一公司只投一次 |
| **登录态** | 不要强杀 Chrome；端口 9222 可能被其他程序占用 |
| **API** | 端点不稳时降 timeout 到 45、max_retries 到 1 |
| **招呼语** | 禁专业名/学校名/就业类型；禁编造数字；禁反问句 |

完整内容见 `PITFALLS.md`，共 837 行。

---

## 五、遇错怎么办（重要）

```
报错了
  ↓
① 先查 PITFALLS.md
   grep -n -A 8 "关键词" PITFALLS.md
  ↓
  ├─ 查到 → 直接用里面的「解法」
  └─ 没查到 ↓
② 自己排查
  ↓
③ 解决后写回 PITFALLS.md
   格式：## [YYYY-MM-DD] 坑标题 / 现象 / 根因 / 解法 / 自检
```

---

## 六、关于 sent_ledger.sample.json

这是**格式样例**，不是真实投递记录。真实台账在 `assets/sent_ledger.json`（主项目里，已被 `.gitignore` 排除）。

字段说明：

| 字段 | 含义 |
|---|---|
| `link` | 岗位详情页 URL（去重主键）|
| `company` | 公司名 |
| `position` | 职位名 |
| `greeting_len` | 招呼语字数（0 表示没发）|
| `greeting_head` | 招呼语前 15 字 |
| `status` | `applied` / `sent` / `void` |
| `sent_at` | 发送时间 |
| `note` | 备注（`auto_default_greeting` / `continue_chat_btn` / `void` 等）|

---

## 七、免责声明

本技能库仅供学习研究。自动化操作违反 BOSS 直聘用户协议，可能导致账号受限；发出的消息无法撤回。使用后果自负。
