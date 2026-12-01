# 架构

```mermaid
flowchart LR
    简历 --> parse --> profile.json --> infer --> crawl_params.json
    crawl_params.json --> crawl --> 岗位CSV --> match --> scored_jobs.json
    scored_jobs.json --> deep --> match_analysis.json --> merge
    scored_jobs.json --> merge --> qualified_jobs.json --> materials --> verify --> render
    render --> 人工确认 --> apply
```

流水线默认单阶段，只有 `--to` 才连跑。apply 独立运行，必须显式 `--yes`；没有确认时只打印计划。

目录：

```text
scripts/paths.py                 唯一权威路径模块
scripts/llm/                    双协议请求与分阶段配置
scripts/prompts/                UTF-8 文本模板
scripts/utils/                  文件读写、重试、预检与清理
scripts/stages/                 阶段 CLI
scripts/zhilian/                站点适配与爬虫
scripts/matcher/                评分与深度匹配
scripts/verify/                 事实核查
scripts/deliver/                渲染与投递
runs/<时间戳>/state/             本轮状态
runs/<时间戳>/materials/         本轮材料
runs/<时间戳>/deliver/           可交付材料
runs/<时间戳>/intermediate/      可重建产物与用量
runs/LATEST.txt                 最近运行的绝对路径
job_data/                       跨运行岗位 CSV
.state/sent_ledger.json          跨运行投递台账
config/llm_config.json           项目配置（忽略提交）
```

| 源仓库设计 | 新项目实现 |
| --- | --- |
| assets/<时间戳> | runs/<时间戳>，保持 LATEST 指针 |
| BOSS 页面访问 | zhilian 独立站点适配 |
| resume_matcher 导出路径 | paths.py 集中路径 |
| requests 单一客户端 | 保留 anthropic/openai，按URL和模型自动判定，可显式provider/protocol |
| 分阶段模型与重问 | resolve(stage=...) 与 chat_json，解析失败附原文重问一次 |
| 逐条异常隔离 | map_concurrent 返回有序 Outcome 列表 |

LLM 配置优先级：CLI > 环境变量 > 项目 `config/llm_config.json` > 用户配置 > 默认值。用户配置位于 `~/.config/zhilian-auto-apply/config.json`，Windows 有 APPDATA 时位于其下。文件内部 stages.<stage> 覆盖顶层，环境变量仍覆盖阶段配置。主要变量为 ZHAOPIN_LLM_API_KEY/BASE_URL/MODEL/PROVIDER，兼容 LLM_*、OPENAI_*、ANTHROPIC_*；key 按协议选择，避免混用不同服务密钥。预检只打印脱敏 key 与来源。

请求默认超时120秒，网络/暂时HTTP错误重试1次，支持 Retry-After 与抖动。永久HTTP错误直接失败。每次逻辑调用按统一字段记录用量；给 run_dir 时写 intermediate/llm_usage.jsonl，另尽力写 DSH_STATE_DIR 或 runs/.state 的全局记录，记账失败不影响业务。

所有状态文件由同目录临时文件加 os.replace 原子替换；CSV 使用 utf-8-sig，其余文本显式 UTF-8。清理工具只删 intermediate，不清除状态或投递记录。
