# 智联招聘站点契约（zhilian site contract）

> 本文件是 **task-2 的交付物之一**，服务于 `scripts/zhilian/` 下的 `crawler.py`（抓取）与 `apply.py`（投递）。
> 它只描述**接口契约与页面结构**，不含任何真实抓取数据。

## 0. 证据等级声明（请先读这一段）

本文每个结论都标了等级，**不要把「已核实」误读成「实测跑通」**：

| 标记 | 含义 |
| --- | --- |
| **已核实** | 用**未登录**的公开请求就能观察到（HTTP 响应体、渲染后的公开页面文本）。写这份契约的人亲眼看过响应内容。 |
| **待联机验证** | 依据公开资料 / 同类站点（BOSS 版）/ 页面文本推测，**没有在登录态下核对过**。代码里对应项都带 `# 待实测确认` 注释。 |

写这份文档的人**从未登录过智联账号**，也没有走过一次投递。所有登录后行为（cookie 名、投递按钮、IM 面板、验证码形态）都属于「待联机验证」。

---

## 1. 登录态判定

登录页：`https://login.zhaopin.com/`（**待联机验证**；智联历史上还用过 `passport.zhaopin.com`）。

`selectors.LOGIN` 按「**URL → cookie → 元素**」三级判定，crawler 应照这个顺序实现（沿用 BOSS 版 `auth.py` 的三段式）：

| 级 | 键 | 命中含义 | 等级 |
| --- | --- | --- | --- |
| 1 | `url_captcha` | URL 含 `security-check` / `captcha` / `verify` / `security verification` → **风控页**，不是「未登录」 | 已核实（EdgeOne 挑战页的判定文案） |
| 1 | `url_login` | URL 含 `login.zhaopin.com` / `passport.zhaopin.com` / `/login` → 未登录 | 待联机验证 |
| 1 | `url_logged_in` | URL 含 `/user/` `/resume/` `/chat/` `/geek/` `/c/resume` → 已登录 | 待联机验证 |
| 2 | `cookie_captcha` | cookie 出现 `EO-Bot-Captcha-Token` → **风控页** | **已核实** |
| 2 | `cookie_logged_in` | `zp_token` / `x-zp-client-id` / `login` / `atoken` / `zhaopin_session` 任一存在 → 已登录 | 待联机验证（名字取自公开前端代码，未在登录态确认） |
| 3 | `el_captcha` | `#captcha`、`script[src*='TEOCaptchaWidget']`、文字「Security Verification」「正在验证连接安全性」、极验/易盾面板 → 风控页 | **已核实**（前两条） |
| 3 | `el_login_button` | `.login-btn` / 文字「登录/注册」→ 未登录 | 待联机验证 |
| 3 | `el_logged_in` | `.user-info` / 文字「我的简历」「退出登录」→ 已登录 | 待联机验证 |

**判定纪律（重要）**：

1. 先判风控页，再判未登录 —— 否则风控页会被误报成「请登录」，用户反复登录也过不去。
2. 三级都判不出时**默认按已登录处理**（与 BOSS 版 `auth.py` 一致）：宁可多抓一页失败，也不要在用户已登录时误报「请重新登录」。
3. `ensure_login()` 必须**只检测、不代登录**：扫码由用户完成，程序等待 + 复检（BOSS 版上限 5 次）。非交互环境（stdin 非 tty）打印 `[LOGIN_NEEDED]` 后退出。
4. 登录成功必须让浏览器**正常退出**（`page.quit()`）才能把 cookie 落盘到 `runs/chrome_user_data`。

---

## 2. 搜索 URL 模板

```
https://sou.zhaopin.com/?jl=<城市编码>&kw=<URL 编码的关键词>&p=<页码>
```

- `jl`：城市编码，**已核实**的部分见 `scripts/zhilian/city_codes.py`（24 个，两源交叉确认；如 北京=530、上海=538、杭州=653、全国=489）。
- `kw`：关键词，需 `urllib.parse.quote`。
- `p`：页码，从 1 开始（**待联机验证**：未见分页条实际渲染）。
- 兼容旧路径：`https://www.zhaopin.com/sou/jl<编码>/kw<编码串>/p<页码>` —— **已核实该路径存在**（返回「暂未找到符合你要求的职位」），但 `kw` 段的编码规则**未破译**，不要用。
- 城市频道页：`https://www.zhaopin.com/<拼音>/`（如 `/beijing/`）**已核实可访问**，含「推荐职位」「最新招聘」，可作为 `jl` 缺省时的兜底入口。

**`jl` 与接口里的 `cityId` 是否同一套编码：待联机验证。** 目前证据（`position-detail-new` 返回 `cityId: 653`，而公开城市表里杭州也是 653）指向「是同一套」，但只有两个样本。

---

## 3. 详情 URL 形态

| 形态 | 例子 | 等级 |
| --- | --- | --- |
| 老版 | `http://jobs.zhaopin.com/<job_id>.htm` | **已核实**（接口返回的 `positionUrl` 就是这个形状） |
| 新版 | `https://www.zhaopin.com/jobdetail/<job_id>.htm` | 已核实该前缀存在，具体路径拼接待联机验证 |
| 公司页 | `http://company.zhaopin.com/<company_number>.htm` | **已核实**（接口 `detailedCompany.companyUrl`） |

`job_id` 形态：`CC` + 公司数字编号 + `J` + 数字，例如 `CC281784280J40109517108`；也有带字母的变体（`CCL...`）。
`extract_job_id()` 的正则已兼容这两种，并且**优先从 URL 取、其次从 HTML 全文取**。

---

## 4. 内嵌 JSON 的位置

智联不同时期用过多套服务端渲染方案，`extract_embedded_json()` 依次尝试：

| 位置 | 说明 | 等级 |
| --- | --- | --- |
| `<script id="__NEXT_DATA__" type="application/json">` | Next.js | 待联机验证（智联是否用 Next.js 未确认） |
| `window.__INITIAL_STATE__ = {...}` | 常见于老版 SSR | 待联机验证 |
| `window.__NUXT__ = ...` | Nuxt | 待联机验证 |
| `window.__PRELOADED_STATE__` / `__DATA__` / `__APOLLO_STATE__` / `__INITIAL_PROPS__` | 其他 SSR 框架 | 待联机验证 |

解析纪律：**花括号配平扫描**（跳过字符串字面量与转义），不用贪婪正则；容忍尾逗号与 JS 的 `undefined`。

**更可靠的替代通路（已核实）**：详情接口

```
GET https://fe-api.zhaopin.com/c/i/jobs/position-detail-new?number=<job_id>
```

- **无需 cookie**，HTTP 200，`{"code":200,"data":{"detailedPosition":{...},"detailedCompany":{...}}}`。
- `detailedPosition` 53 个字段，已确认含：`positionName` `number` `companyName` `companyNumber` `salary60` `education` `positionWorkingExp` `positionWorkCity` `positionCityDistrict` `cityId` `workAddress` `positionPublishTime` `jobDesc`（HTML） `skillLabel`(list) `welfareLabel`(list) `workType` `jobTypeLevelName` `positionUrl` `chatWindow`(int) `hasAppliedPosition`(bool) `applyType` `rpoProxied`(代招) `staff`(dict)。
- `detailedCompany` 15 个字段：`companyName` `companyNumber` `companySize` `industryNameLevel` `financingStageName` `companyDescription` `companyUrl` 等。
- 岗位不存在/已下线：`{"code":500,"apiCode":211}` —— **已核实**，可作为「失效岗位」的判定。
- `staff` 里的 HR 字段名**未逐个确认**（`staffName` / `hrJob` / `lastOnlineTimeText` 是推测，待联机验证）。

搜索接口 `https://fe-api.zhaopin.com/c/i/sou?start=0&pageSize=20&cityId=<码>&kw=<词>&kt=3` **已核实存在但 `results` 为空**（需要签名参数或已废弃）。**不要依赖它取列表**，列表走「页面内嵌 JSON → DOM」两条路。

---

## 5. 列表字段的来源

### 5.1 DOM 卡片（首选兜底）

**已核实**的卡片文本形态（来自渲染后的搜索页）：

```
**-**元            ← 薪资（脱敏时就是这五个字符）
Python开发工程师    ← 职位名
北京 石景山 苹果园   ← 城市 + 区域 + 商圈，三段式
```

即：**薪资 / 职位名 / 城市·区域** 是三个独立文本块，用空格分隔的是城市-区域-商圈。

### 5.2 接口/JSON 字段（更可靠）

`skillLabel` / `welfareLabel` 是**数组**，`parsers` 用 `|` 连接；`jobDesc` 是**HTML**，需要去标签转文本。

---

## 6. 分页与反爬

| 项 | 值 | 等级 |
| --- | --- | --- |
| 单页条数 | 约 20（`pageSize=20` 是接口默认值） | 待联机验证 |
| 翻页参数 | `p=2,3,...` | 待联机验证 |
| 结束条件 | 接口 `isEndPage=1`；DOM 上「下一页」按钮消失/置灰 | 已核实字段存在 |
| 随机间隔 | 列表 1.4s ± 0.6s，详情 3s（沿用 BOSS 版，智联未实测） | 待联机验证 |
| 详情批量冷却 | 每 30 条冷却 30s | 待联机验证 |
| 单页重复率熔断 | 本页 ≥80% 的链接已在本次运行出现过 → 判定被「喂假页」，跳过 | 待联机验证 |
| 验证码 | 见下 | **已核实表现形态** |

### 验证码 / 风控的表现（**已核实**）

未登录直接 `urllib` 请求 `sou.zhaopin.com` 时，返回的是**约 2.1 KB 的腾讯云 EdgeOne 挑战页**，特征：

- 页面标题/文案含 `Security Verification`、`正在验证连接安全性`；
- 引入 `captcha.eo.gtimg.com/TEOCaptchaWidget.js`，`appid=25200697`；
- 设置 cookie `EO-Bot-Captcha-Token`；
- 不是岗位列表，也不含任何职位数据。

**判定建议**：响应体长度 < 5 KB 且含上述任一特征 → 立即停止抓取、保存 HTML 快照到 `runs/`、提示用户手动打开浏览器过一次验证。**不要在风控页上重试**（会加深风控）。

登录态下是否还会弹滑块/点选验证码：待联机验证。

---

## 7. 去重键

`parsers.dedupe_key(job)` 的三级回退：

1. `id:<job_id>` —— 最可靠，跨 URL 形态稳定（`jobs.zhaopin.com/CC...htm` 与 `www.zhaopin.com/jobdetail/CC...htm` 同 id）。
2. `link:<normalize_link(link)>` —— 去 `utm_*`/`spm`/`at`/`rt`/`from`/`source` 等 tracking 参数、去 fragment、去尾斜杠、host 小写、`m.zhaopin.com`→`www.zhaopin.com`。
3. `meta:<title>|<company>` —— 既无 id 又无 link 时的兜底。
4. 都没有 → `""`（调用方应视为「无法去重」，`data_loader` 会用「文件名+行号」占位，避免把不同残行合并）。

**跨次抓取**：`data_loader.load_job_data()` 也按同一 key 去重并保序，所以 `job_data/*.csv` 累积多份也不会重复计入匹配。

---

## 8. 可沟通 / 不可沟通

采集阶段记录 IM 能力。投递阶段优先检查在线简历申请入口。

| 判据 | 含义 | 等级 |
| --- | --- | --- |
| 接口 `chatWindow == 1` | 该岗位开放 IM 沟通 | 已核实字段存在，取值含义待联机验证 |
| DOM 存在 `chat_input`（`.chat-input textarea` / `textarea[class*='chat']`） | 页面上真有输入框 → 可沟通 | 待联机验证 |
| 投递成功框里的「继续沟通」 | 打开智联 IM 会话 | 分支提交 `0671bc2` 的联机记录 |
| 详情页「聊一聊」 | 可尝试直接发起 IM | 待联机验证 |
| 只有「立即申请」「投递简历」且无输入框 | 不可沟通，走一键投递 | 待联机验证 |

`parsers` 输出 `can_chat: bool | None`：**`None` 表示没判出来**，不要当成 `False`。

---

## 9. 投递两条路径

| 路径 | 入口 | 步骤 | 等级 |
| --- | --- | --- | --- |
| A. 一键投递 | `DELIVERY["apply_button"]` 命中「立即申请 / 立即投递」 | 打开弹窗 → 选择在线简历 → 点击弹窗的「投递简历」 → 回读已投递或成功提示 | 分支提交 `0671bc2` 的联机记录 |
| A. 投递后的沟通 | `DETAIL["chat_continue"]` | 确认申请后打开本次新进入的 `https://i.zhaopin.com/im` 会话，发送并回读消息气泡 | 页面入口和主要选择器来自分支提交 `0671bc2`，本次修复通过离线验证 |
| B. 直接 IM | 申请入口缺失且 `DELIVERY["chat_button"]` 或 `DELIVERY["chat_input"]` 可用 | 找到会话输入框后填招呼语，点击发送并回读气泡 | 待联机验证 |

本地 PNG 由交付阶段生成。当前执行路径使用在线简历和文字招呼语，图片附件由用户手动发送。

**安全约束**（来自 PLAN.md）：投递必须显式 `--yes`，`pipeline` 永不自投；单次运行设上限；失败不重试（重试容易触发风控）。

---

## 10. 字段 → 解析器函数 → 选择器组

| 字段（`JOB_FIELDS`） | 解析器函数 | 选择器组 | 主要来源 |
| --- | --- | --- | --- |
| `job_id` | `extract_job_id()` | `LIST.job_id` / `DETAIL.job_id` | URL 正则优先，其次 `data-jobid` 属性 |
| `title` | `parse_job_list` / `_job_from_card` | `LIST.title` | JSON `positionName` → DOM `a.joblist-box__item__title` |
| `company` | 同上 | `LIST.company` | JSON `companyName` → DOM `.joblist-box__item__company` |
| `company_url` | 同上 | `DETAIL.company_url` | `company.zhaopin.com/<companyNumber>.htm` |
| `salary` | `normalize_salary()` | `LIST.salary` | JSON `salary60` → DOM；脱敏 `**-**元` 归一为 `""` |
| `city` | `_split_city()` | `LIST.city` | 「北京 石景山 苹果园」切三段 |
| `district` | `_split_city()` | `LIST.district` | 同上第二段 |
| `degree` | `normalize_degree()` | `LIST.degree` | 「大专/本科/硕士」→ 标准值 |
| `experience` | `normalize_experience()` | `LIST.experience` | 「1-3年」「经验不限」→ 标准值 |
| `job_type` | — | — | JSON `workType`（全职/兼职/实习/校园） |
| `scale` | — | — | JSON `companySize`（20-99人…） |
| `industry` | — | — | JSON `industryNameLevel` |
| `skills` | `_join_labels()` | `LIST.tags` | JSON `skillLabel` 数组，`|` 连接 |
| `welfare` | `_join_labels()` | `LIST.tags` | JSON `welfareLabel` 数组 |
| `hr_name` | — | `DETAIL.hr_name` | JSON `staff.staffName` → DOM `.staff-name` |
| `hr_title` | — | `DETAIL.hr_title` | JSON `staff.hrJob` → DOM `.staff-info` |
| `hr_active` | — | `DETAIL.hr_active` | 「在线」「今日回复50+次」「刚刚活跃」等文案 |
| `link` | `normalize_link()` | `LIST.link` / `DETAIL.link` | `jobs.zhaopin.com/<id>.htm` |
| `detail_jd` | `parse_job_detail()` + `split_jd()` + `detail_to_job_fields()` | `DETAIL.jd` / `DETAIL.requirement` | 「岗位职责」段 + 「任职要求」段合并 |
| `company_info` | `parse_job_detail()` | `DETAIL.company_info` | JSON `companyDescription` → DOM `.company-info__detail` |
| `source_keyword` | crawler 填 | — | 触发这条记录的关键词 |
| `crawled_at` | crawler 填 | — | ISO8601 时间戳 |

**公开函数清单**（crawler / data_loader 只准用这些）：

```python
from zhilian.parsers import (
    JOB_FIELDS, parse_job_list, parse_list_json, parse_list_dom,
    parse_job_detail, parse_detail_json, parse_detail_dom,
    extract_embedded_json, extract_job_id, normalize_link, normalize_salary,
    normalize_degree, normalize_experience, split_jd, dedupe_key,
    detail_to_job_fields, merge_detail_into_job,
)
from zhilian.city_codes import resolve_city, city_url_name, has_verified_code
from zhilian.data_loader import load_job_data, list_available_job_files
```

`parse_list_dom` / `parse_detail_dom` 传 HTML 字符串时会自动退化成 HTML 分支 —— 便于离线回归和把 `page.html` 落盘后重放。

---

## 11. 风险与待实测确认清单

按「不确认就会写错代码」的优先级排序。**打勾前不要声称已验证。**

### 高风险（会直接导致抓不到 / 投错）

- [ ] **登录 cookie 名**：`zp_token` / `x-zp-client-id` 等来自公开前端代码，未在登录态确认。判错会导致「已登录却一直提示登录」。
- [ ] **列表页真实 class 名**：`.joblist-box__item` 系列是历史资料 + 同类站点推断。抓取前必须先 `dump_html` 一页人工核对，再回填 `selectors.LIST`。
- [ ] **投递按钮文案与流程**：是「立即申请」还是「投递简历」、点了之后是弹窗选简历还是直接提交，**完全未验证**。`apply.py` 必须先 dry-run 打印将要点的元素。
- [ ] **IM 输入框选择器**：`.chat-input textarea` 未验证；智联可能用 contenteditable 而非 textarea。
- [ ] **`jl` 与 `cityId` 是否同一套编码**：仅两个样本吻合。若不同，城市码表要拆成两张。

### 中风险（会影响数据质量）

- [ ] **`staff` 里 HR 字段名**：`staffName`/`hrJob`/`lastOnlineTimeText` 为推测，需 dump 一次完整 `staff` 对象确认。
- [ ] **`chatWindow` 取值含义**：`1` = 可沟通？未验证。
- [ ] **脱敏薪资**：`**-**元` 之外是否还有「面议」「薪资面议」等形态（`面议` 已按有信息量保留）。
- [ ] **分页**：`p=` 是否 1 起、单页是否 20 条、末页如何表现。
- [ ] **城市码缺口**：`city_codes.CITY_CODES_PENDING` 里 14 个省会/首府 + 30 余城市无编码。补齐方法见该文件 docstring（切城市 → 看 URL 的 `jl` → 用它搜一次**回验**城市名 → 才移入 `CITY_CODES`）。
- [ ] **`www.zhaopin.com/sou/jl<码>/kw<串>/p<n>` 的 `kw` 编码**：未破译，暂不使用。

### 低风险（已知可控）

- [x] **未登录请求会被 EdgeOne 拦截**：已核实（2.1 KB 挑战页 + `EO-Bot-Captcha-Token`）。crawler 必须把「响应体过小 + 含挑战页特征」当作硬停信号。
- [x] **详情接口无需 cookie**：已核实（`position-detail-new` 200）。
- [x] **失效岗位返回 `apiCode: 211`**：已核实。
- [x] **`fe-api.zhaopin.com/c/i/sou` 列表接口取不到数据**：已核实（`results: []`），已放弃该通路。
- [x] **公司链接是 `company.zhaopin.com/<CZ...>.htm`**：已核实。

### 验证方法（给 crawler 成员）

1. `python -m scripts.zhilian.crawler --dump-html runs/debug/list.html --dry-run`，人工打开核对 class 名；
2. 把核对结果直接改 `scripts/zhilian/selectors.py`（**只改这一处**），重跑 `pytest tests/test_zhilian_parsers.py tests/test_parsers.py`；
3. 夹具里补一张真实结构的卡片（脱敏后），把「待实测确认」注释改成「实测」，并在本文件对应行改等级。
