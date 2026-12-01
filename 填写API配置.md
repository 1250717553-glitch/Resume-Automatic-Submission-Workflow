# 填写 API 配置

> 本文件说明如何配置大模型 API。**所有 LLM 分析都走你自己配置的端点**，本项目不自带 key。

---

## 一、要改哪个文件

```
D:\投递简历\boss-crawler-skill\assets\llm_config.json
```

如果不存在，先复制模板：

```bash
cd D:\投递简历\boss-crawler-skill\assets
cp llm_config.example.json llm_config.json
```

---

## 二、文件内容（逐字段说明）

```json
{
  "base_url": "https://api.deepseek.com/v1",
  "api_key": "sk-你的密钥",
  "model": "deepseek-chat",
  "protocol": "openai",
  "timeout": 45,
  "max_retries": 1,
  "concurrency": 4,
  "temperature": 0.3,
  "json_mode": true,
  "max_tokens": 1500,
  "stages": {}
}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `base_url` | ✅ | API 地址，**必须带版本段**（`/v1` 或 `/api/v3`），不带会 404 |
| `api_key` | ✅ | 你的密钥，不要提交到 Git |
| `model` | ✅ | 模型 ID，必须是该服务商的合法名称，写错会 `model_not_found` |
| `protocol` | ✅ | `openai`（走 `/chat/completions`）或 `anthropic`（走 `/v1/messages`）|
| `timeout` | ⬜ | 单次请求超时秒数，默认 120；端点不稳时建议降到 45 |
| `max_retries` | ⬜ | 失败重试次数，默认 3；端点不稳建议降到 1 |
| `concurrency` | ⬜ | 并发数，默认 4 |
| `temperature` | ⬜ | 生成随机性，0.3 偏稳定 |
| `json_mode` | ⬜ | 是否用 JSON 模式，部分兼容端点不支持，报错就改 false |
| `max_tokens` | ⬜ | 单次最大输出 tokens，招呼语建议 1500 |
| `stages` | ⬜ | 分阶段覆盖模型，见下文 |

---

## 三、常见服务商配置示例

### DeepSeek 官方

```json
{
  "base_url": "https://api.deepseek.com/v1",
  "api_key": "sk-xxx",
  "model": "deepseek-chat",
  "protocol": "openai"
}
```

### 智谱 GLM

```json
{
  "base_url": "https://open.bigmodel.cn/api/paas/v4",
  "api_key": "xxx",
  "model": "glm-4-flash",
  "protocol": "openai"
}
```

### 通义千问

```json
{
  "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
  "api_key": "sk-xxx",
  "model": "qwen-plus",
  "protocol": "openai"
}
```

### 火山方舟（豆包）

```json
{
  "base_url": "https://ark.cn-beijing.volces.com/api/v3",
  "api_key": "xxx",
  "model": "doubao-pro-32k",
  "protocol": "openai"
}
```

### 本地 ollama

```json
{
  "base_url": "http://localhost:11434/v1",
  "api_key": "ollama",
  "model": "qwen2.5:14b",
  "protocol": "openai"
}
```

---

## 四、分阶段用不同模型（可选）

`stages` 段可以给不同阶段配不同模型，省钱又提质：

```json
{
  "base_url": "https://api.deepseek.com/v1",
  "api_key": "sk-xxx",
  "model": "deepseek-chat",
  "stages": {
    "parse":    { "model": "deepseek-chat" },
    "infer":    { "model": "deepseek-chat" },
    "deep":     { "model": "deepseek-reasoner", "concurrency": 6 },
    "greeting": { "model": "deepseek-chat" },
    "resume":   { "model": "deepseek-reasoner" }
  }
}
```

阶段名必须**逐字写对**，写错不报错、只是静默不生效：

| 阶段名 | 对应脚本 | 用途 |
|---|---|---|
| `parse` | `parse_resume.py` | 简历解析 |
| `infer` | `infer_params.py` | 爬取参数推断 |
| `deep` | `deep_analyze.py` | 岗位深度匹配 |
| `greeting` | `gen_materials.py` | 招呼语生成 |
| `resume` | `gen_materials.py` | 简历优化 |

---

## 五、配好后必须验证

```bash
cd D:\投递简历\boss-crawler-skill

# 只看配置，不发请求
./.venv/Scripts/python.exe scripts/utils/llm_check.py --no-call

# 真发一次最小请求验证连通
./.venv/Scripts/python.exe scripts/utils/llm_check.py

# 额外验证 JSON 模式（多个阶段依赖）
./.venv/Scripts/python.exe scripts/utils/llm_check.py --json
```

**成功标志**：

```
✅ 文本调用正常，模型回复：可用
✅ JSON 模式正常：{'ok': True, 'n': 1}
```

---

## 六、故障排查（按顺序）

| 报错 | 原因 | 解决 |
|---|---|---|
| `401 Authentication Fails` | api_key 错 | 检查 key 是否复制完整 |
| `404 Not Found` | base_url 缺版本段 | 加上 `/v1` 或 `/api/v3` |
| `model_not_found` | 模型名不对 | 用 `curl <base>/v1/models` 查真实模型列表 |
| `json_mode` 相关错误 | 端点不支持 JSON 模式 | 配置里 `json_mode` 改 false |
| 连接超时 | 端点不稳或网络问题 | 降 `timeout` 到 45，`max_retries` 到 1 |
| 返回 content 为空 | 推理模型把 token 用在了 reasoning_content | 加大 `max_tokens` 到 1500+ |

### 查端点真实可用模型

```bash
curl -s -H "Authorization: Bearer <你的key>" <base_url>/models
```

**注意**：`/models` 列表里有，不代表有权限用。要真的发一次请求才算验证。

---

## 七、安全提醒

| 事项 | 说明 |
|---|---|
| **不要提交到 Git** | `assets/` 已在 `.gitignore` 里，但自己 fork 时注意 |
| **不要分享** | key 泄露会被盗刷 |
| **简历会发给端点** | 换成第三方中转时，简历全文会经过那家服务商 |

---

## 八、当前已知可用的端点（2026-12-01 实测）

| 端点 | 模型 | 状态 |
|---|---|---|
| `https://api.beichenapi.com/v1` | `deepseek-v4.1-flash`、`deepseek-v4-pro` | ✅ 可用，偶有超时 |
| `https://d1api.xin/v1` | `glm-5.3`、`glm-5.3-flash`、`kimi-k3.1-pro` | ⚠️ 无 DeepSeek 模型 |

**这两个都是第三方中转**，不是官方。官方地址见第三节。
