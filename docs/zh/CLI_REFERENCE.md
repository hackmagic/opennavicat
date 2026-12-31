# OpenNavicat CLI 参考手册

> 本文件由 `scripts/gen_docs.py` 从 `open_navicat/cli/app.py` 自动生成，请勿手工编辑 —— 修改后运行 `poetry run python scripts/gen_docs.py --lang zh_CN`。
> 版本：0.15.0 | 可执行命令：115 条 | 命令分组：19 个

下表列出 `opennavicat` CLI 的全部可执行子命令。顶层别名只记录一次：`ask` 是 `ai` 的别名。

## 顶层选项

| 选项 | 类型 | 说明 |
|---|---|---|
| `--version`, `-v` | bool | 显示版本号并退出 |
| `--fun` | bool | 随机显示一条数据库冷知识 |
| `--install-completion` | bool | 为当前 shell 安装命令补全。 |
| `--show-completion` | bool | 显示当前 shell 的补全脚本，便于复制或自定义安装。 |

## 命令分组总览

| 分组 | 命令数 | 说明 |
|---|---:|---|
| `ai` | 15 | AI 驱动的数据库助手 |
| `audit` | 4 | 读取、校验与导出审计轨迹 |
| `backup` | 9 | 备份、恢复与定时任务 |
| `batch` | 7 | 受保护的数据批量操作：模板、规划、预览、应用、状态 |
| `cloud` | 1 | 云数据库发现 |
| `conn` | 14 | 连接管理 |
| `data` | 6 | 数据浏览、导出、导入与同步 |
| `init` | 1 | 交互式初始化向导 |
| `mcp` | 6 | 通过 MCP 把这些数据库提供给 AI 客户端 |
| `migrate` | 6 | 可审查的变更：规划、审查、应用、回滚 |
| `plugin` | 12 | 插件安装、信任与生命周期管理 |
| `policy` | 4 | 显示、校验与创建访问策略 |
| `query` | 6 | SQL 查询执行与自然语言查询 |
| `schema` | 8 | 数据库结构管理与设计 |
| `snippet` | 4 | 管理可复用的 SQL 片段 |
| `sql` | 2 | SQL 方言翻译与优化 |
| `template` | 2 | 社区模板与入门项目 |
| `update` | 6 | 检查、下载与安装更新 |
| `workspace` | 2 | 仓库中提交的 .opennavicat 目录：策略与迁移 |
| **合计** | **115** | 19 个命令分组 |

## `opennavicat ai`

AI 驱动的数据库助手

### `opennavicat ai agent`

ReAct 智能体 —— 自行推理、生成 SQL、执行并迭代。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `request` | string | 是 | 交给智能体执行的自然语言需求 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称 |
| `--db`, `-d` | string | 否 | 数据库名称 |
| `--steps` | int | 否 | 最大推理步数 |

### `opennavicat ai anomaly`

检测表数据中的异常值。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `table` | string | 是 | 表名 |
| `column` | string | 是 | 列名 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称 |

### `opennavicat ai ask`

就数据库结构与数据向 AI 提问。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `question` | string | 是 | 关于你的数据库，问什么都行 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称（用于提供上下文） |

### `opennavicat ai build`

对话式查询构建器 —— 描述你的需求，逐步打磨 SQL。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `description` | string | 否 | 描述你要构建的查询 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称（用于提供结构上下文） |
| `--show-schema`, `-s` | bool | 否 | 显示已加载的结构上下文 |

### `opennavicat ai chat`

交互式 AI 对话 —— 围绕你的数据库聊一聊。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称（用于提供实时上下文） |
| `--prompt`, `-p` | string | 否 | 可选的初始提示词 |
| `--interactive`, `--once` | bool | 否 | 进入交互式会话 |

### `opennavicat ai chat-history`

查看或清除已保存的对话历史。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `action` | string | 否 | 操作：show（查看）、clear（清除） |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--session`, `-s` | string | 否 | 会话 ID |

### `opennavicat ai config`

配置 AI 提供商设置。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--provider`, `-p` | string | 否 | AI 提供商：openai\|deepseek\|ollama\|custom |
| `--api-key`, `-k` | string | 否 | API 密钥 |
| `--api-base`, `-b` | string | 否 | API 基础地址 |
| `--model`, `-m` | string | 否 | 模型名称 |
| `--show`, `-s` | bool | 否 | 显示当前配置 |

### `opennavicat ai data-quality`

分析某张表中的数据质量问题。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `table` | string | 是 | 表名 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称 |

### `opennavicat ai explain`

用日常语言解释一条 SQL 查询在做什么。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `sql` | string | 是 | 要解释的 SQL 查询 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称 |

### `opennavicat ai fix`

修复一条出错的 SQL —— 提供查询语句，可附上报错信息。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `sql` | string | 是 | 报错的 SQL 查询 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--error`, `-e` | string | 否 | 数据库返回的错误信息 |

### `opennavicat ai optimize`

分析一条 SQL 查询并给出优化建议。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `sql` | string | 是 | 要优化的 SQL 查询 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称（用于提供结构上下文） |
| `--explain`, `--no-explain` | bool | 否 | 附带 EXPLAIN 数据 |

### `opennavicat ai review`

审查 SQL 的安全性与性能问题。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `sql` | string | 是 | 要审查的 SQL 查询 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称（用于提供结构上下文） |

### `opennavicat ai schema`

交互式多轮结构设计 —— 逐步打磨你的数据库结构。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `description` | string | 否 | 用于设计结构的初始描述（或改用 --ddl） |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--ddl` | string | 否 | 基于已有的 DDL 开始 |
| `--deploy`, `-d` | bool | 否 | 把最终的 DDL 部署到数据库 |
| `--conn`, `-c` | string | 否 | 用于部署的连接名称 |

### `opennavicat ai tables`

AI 结构设计 —— 用日常语言描述数据模型，直接得到 DDL。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `description` | string | 是 | 描述你需要哪些表 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称（可选，用于部署） |
| `--deploy`, `-d` | bool | 否 | 把 DDL 部署到数据库 |

### `opennavicat ai test`

用当前或指定的配置测试 AI 连接。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--provider`, `-p` | string | 否 | 要测试的提供商 |
| `--api-key`, `-k` | string | 否 | API 密钥 |
| `--api-base`, `-b` | string | 否 | API 基础地址 |
| `--model`, `-m` | string | 否 | 模型名称 |

---

## `opennavicat audit`

读取、校验与导出审计轨迹

### `opennavicat audit export`

将审计轨迹写入文件，不含任何结果行。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `path` | string | 是 | 目标文件 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--format`, `-f` | string | 否 | jsonl 或 json |
| `--limit`, `-n` | int | 否 | 0 表示导出全部 |

### `opennavicat audit list`

列出最近的审计操作，最新的在前。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--action` | string | 否 | 按工具/命令名称过滤 |
| `--decision` | string | 否 | 按决策过滤 |
| `--outcome` | string | 否 | 按结果过滤 |
| `--limit`, `-n` | int | 否 | - |
| `--json` | bool | 否 | - |

### `opennavicat audit show`

完整显示某一条审计事件。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `event_id` | string | 是 | 事件 ID，例如 evt_1a2b3c |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--json` | bool | 否 | - |

### `opennavicat audit verify`

重新计算哈希链，并报告第一个异常事件。

_该命令没有参数或选项。_

---

## `opennavicat backup`

备份、恢复与定时任务

### `opennavicat backup create`

将数据库备份为 SQL 文件。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `database` | string | 是 | 数据库名称 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--output`, `-o` | string | 否 | 输出文件（默认：{db}_{date}.sql） |
| `--conn`, `-c` | string | 否 | 连接名称 |
| `--compress`, `-z`, `--no-compress`, `-Z` | bool | 否 | 使用 gzip 压缩 |

### `opennavicat backup delete`

删除一个备份文件。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `file_path` | string | 是 | 要删除的备份文件路径 |

### `opennavicat backup history`

显示备份历史。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--limit`, `-n` | int | 否 | 显示的记录条数 |

### `opennavicat backup job-remove`

移除一个定时任务。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `job_id` | string | 是 | 要移除的任务 ID |

### `opennavicat backup job-toggle`

启用或停用一个定时任务。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `job_id` | string | 是 | 要启用/停用的任务 ID |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--enable`, `--disable` | bool | 否 | 启用或停用 |

### `opennavicat backup jobs`

列出全部定时备份任务。

_该命令没有参数或选项。_

### `opennavicat backup list`

列出备份文件。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--path`, `-p` | string | 否 | 要扫描的目录（默认：./backups） |

### `opennavicat backup restore`

从备份文件恢复数据库。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `database` | string | 是 | 数据库名称 |
| `input_file` | string | 是 | 要恢复的备份文件 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称 |
| `--create-db`, `--no-create-db` | bool | 否 | 数据库不存在时自动创建 |

### `opennavicat backup schedule`

用 cron 表达式安排周期性备份。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `database` | string | 是 | 数据库名称 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--cron` | string | 否 | Cron 表达式（默认：每天凌晨 2 点） |
| `--conn`, `-c` | string | 否 | 连接名称 |
| `--output-dir`, `-o` | string | 否 | 备份输出目录 |
| `--compress`, `-z`, `--no-compress`, `-Z` | bool | 否 | 压缩备份文件 |

---

## `opennavicat batch`

受保护的数据批量操作：模板、规划、预览、应用、状态

### `opennavicat batch apply`

应用一个计划。需要审批的计划会打印一条待处理请求的 ID。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `plan_id` | string | 是 | 计划 ID |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--approval-id` | string | 否 | 已批准的请求 ID |
| `--approver` | string | 否 | 审批人身份 |
| `--detach` | bool | 否 | 任务入队后立即返回 |
| `--json` | bool | 否 | 打印 JSON |

### `opennavicat batch cancel`

请求取消一个排队中或正在执行的计划。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `plan_id` | string | 是 | 计划 ID |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--json` | bool | 否 | 打印 JSON |

### `opennavicat batch plan`

校验配方（recipe）并写出不可变、可审查的计划。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--file`, `-f` | string | 否 | 配方 JSON/YAML 文件 |
| `--recipe`, `-r` | string | 否 | 内联的配方 JSON/YAML |
| `--param`, `-p` | string | 否 | 模板参数 KEY=VALUE |
| `--conn`, `-c` | string | 否 | 已保存的连接名称或 ID |
| `--database`, `-d` | string | 否 | 覆盖数据库 |
| `--actor` | string | 否 | 提出该计划的人 |
| `--json` | bool | 否 | 打印 JSON |

### `opennavicat batch preview`

重新生成该计划将要执行的首批行与确切 SQL。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `plan_id` | string | 是 | 计划 ID |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--limit`, `-n` | <intrange 1<=x<=50> | 否 | 显示的行数 |
| `--json` | bool | 否 | 打印 JSON |

### `opennavicat batch show`

显示一个计划，包括已准备的操作与校验和。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `plan_id` | string | 是 | 计划 ID |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--json` | bool | 否 | 打印 JSON |

### `opennavicat batch status`

显示计划状态、进度与逐行结果。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `plan_id` | string | 是 | 计划 ID |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--json` | bool | 否 | 打印 JSON |

### `opennavicat batch templates`

列出内置的批量模板，或某个模板的结构与示例。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--template` | string | 否 | 显示某个模板的详情 |
| `--json` | bool | 否 | 打印 JSON |

---

## `opennavicat cloud`

云数据库发现

### `opennavicat cloud discover`

从云厂商发现数据库实例。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--provider`, `-p` | string | 否 | 云厂商 |
| `--region`, `-r` | string | 否 | AWS 区域 |

---

## `opennavicat conn`

连接管理

### `opennavicat conn add`

新增并保存一个连接，可用 DSN 或逐项参数指定。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--name`, `-n` | string | 是 | 连接名称 |
| `--dsn` | string | 否 | 连接串，例如 postgresql://user:pw@host:5432/db |
| `--engine`, `-e` | string | 否 | 数据库引擎：mysql\|postgresql\|sqlite\|duckdb\|mongodb\|redis\|sqlserver\|clickhouse\|oracle\|tidb\|starrocks\|doris\|cockroachdb\|yugabytedb\|qdrant |
| `--host`, `-h` | string | 否 | 主机地址（sqlite/duckdb 为文件路径） |
| `--port`, `-p` | int | 否 | 端口（0 表示使用引擎默认端口） |
| `--user`, `-u` | string | 否 | 数据库用户名 |
| `--password`, `-P` | string | 否 | 数据库密码 |
| `--database`, `-d` | string | 否 | 默认数据库（sqlite/duckdb 为文件路径） |
| `--charset`, `-c` | string | 否 | 连接字符集 |
| `--ssh-host` | string | 否 | SSH 隧道主机 |
| `--ssh-port` | int | 否 | SSH 隧道端口 |
| `--ssh-user` | string | 否 | SSH 隧道用户名 |
| `--ssh-password` | string | 否 | SSH 隧道密码 |
| `--ssh-key` | string | 否 | SSH 私钥文件路径 |
| `--test`, `-t` | bool | 否 | 保存前先测试连接 |
| `--ssl` | bool | 否 | 为此连接启用 TLS |
| `--ssl-mode` | string | 否 | TLS 验证模式：require、verify-ca 或 verify-full |
| `--ssl-ca` | string | 否 | CA 证书路径 |
| `--ssl-cert` | string | 否 | 客户端证书路径 |
| `--ssl-key` | string | 否 | 客户端私钥路径 |

### `opennavicat conn close`

关闭当前激活的连接。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `name` | string | 否 | 要关闭的连接名称（默认：当前激活的连接） |

### `opennavicat conn edit`

编辑一个已保存的连接。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `name` | string | 是 | 要编辑的连接名称 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--name`, `-n` | string | 否 | 新的连接名称 |
| `--host`, `-h` | string | 否 | 新的主机地址 |
| `--port`, `-p` | int | 否 | 新的端口 |
| `--user`, `-u` | string | 否 | 新的用户名 |
| `--password`, `-P` | string | 否 | 新的密码 |
| `--database`, `-d` | string | 否 | 新的默认数据库 |

### `opennavicat conn engines`

列出支持的数据库引擎，以及对应驱动是否已安装。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--format`, `-f` | string | 否 | 输出格式：table\|json\|csv |

### `opennavicat conn export`

将连接导出为 JSON。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `name` | string | 是 | 要导出的连接名称 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--output`, `-o` | string | 否 | 输出文件路径（默认：{name}.json） |

### `opennavicat conn group delete`

删除一个连接分组（组内连接变为未分组）。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `name` | string | 是 | 要删除的分组名称 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--force`, `-f` | bool | 否 | 跳过确认直接删除 |

### `opennavicat conn group list`

列出全部连接分组。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--format`, `-f` | string | 否 | 输出格式：table\|json\|csv |

### `opennavicat conn group rename`

重命名一个连接分组。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `name` | string | 是 | 当前分组名称 |
| `new_name` | string | 是 | 新的分组名称 |

### `opennavicat conn import`

从 JSON 导入连接。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `file` | string | 是 | 要导入的 JSON 文件路径 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--test`, `-t` | bool | 否 | 保存前先测试连接 |

### `opennavicat conn import-from`

从其他数据库工具的导出文件导入连接。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `file` | string | 否 | DBX .dbx、Navicat .ncx、DBeaver data-sources.json、DataGrip dataSources.xml、RedisDesktopManager JSON 或 Another Redis Desktop Manager .ano 导出文件 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--format`, `-f` | string | 否 | 来源格式：auto\|dbx\|navicat\|dbeaver\|datagrip\|rdm\|another_rdm |
| `--passphrase` | string | 否 | 口令加密 DBX 导出文件的解密码 |
| `--registry`, `-r` | bool | 否 | 从 Windows 注册表读取 Navicat 连接 |
| `--dry-run`, `-n` | bool | 否 | 只显示将导入的内容，不保存 |

### `opennavicat conn list`

列出全部已保存的连接。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--format`, `-f` | string | 否 | 输出格式：table\|json\|csv |

### `opennavicat conn open`

打开（激活）一个连接，供其他命令使用。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `target` | string | 是 | 已保存的连接名称，或一个连接串 |

### `opennavicat conn remove`

删除一个已保存的连接。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `name` | string | 是 | 要删除的连接名称 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--force`, `-f` | bool | 否 | 跳过确认直接删除 |

### `opennavicat conn test`

测试已保存的连接，或直接测试连接串（不保存）。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `target` | string | 是 | 已保存的连接名称，或一个连接串 |

---

## `opennavicat data`

数据浏览、导出、导入与同步

### `opennavicat data browse`

分页浏览表数据，支持过滤。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `table` | string | 是 | 表名（格式：db.table） |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称 |
| `--limit`, `-l` | int | 否 | 最大行数 |
| `--offset`, `-o` | int | 否 | 行偏移量 |
| `--where`, `-w` | string | 否 | WHERE 子句（SQL） |
| `--order` | string | 否 | ORDER BY 子句 |
| `--format`, `-f` | string | 否 | 输出格式：table\|json\|csv |

### `opennavicat data compare`

比较两张表的行级数据（同一连接或跨连接均可）。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `source` | string | 是 | 源表（格式：conn:db.table） |
| `target` | string | 是 | 目标表（格式：conn:db.table） |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--output`, `-o` | string | 否 | 将同步 SQL 保存到文件 |

### `opennavicat data export`

将表数据分页导出到文件。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `table` | string | 是 | 表名（格式：db.table） |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--output`, `-o` | string | 否 | 输出文件路径 |
| `--format`, `-f` | string | 否 | 导出格式：csv\|tsv\|json\|markdown\|xlsx\|sql |
| `--conn`, `-c` | string | 否 | 连接名称 |
| `--where`, `-w` | string | 否 | WHERE 子句（原始 SQL） |
| `--limit`, `-l` | int | 否 | 最大行数（0 表示全部） |
| `--batch-size`, `-b` | int | 否 | 每页行数 |

### `opennavicat data generate`

生成测试数据 —— 可基于规则（不用 AI）或用 AI 生成。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `table` | string | 是 | 目标表（格式：db.table） |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--count`, `-n` | int | 否 | 要生成的行数 |
| `--conn`, `-c` | string | 否 | 连接名称 |
| `--prompt`, `-p` | string | 否 | AI 提示词：描述贴近真实的数据规则（仅 AI 模式） |
| `--method`, `-m` | string | 否 | 生成方式：auto\|ai\|pattern |
| `--preview`, `--yes` | bool | 否 | 插入前先预览 |

### `opennavicat data import`

将文件导入表中：流式处理、类型转换、事务保障。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `table` | string | 是 | 目标表（格式：db.table） |
| `file` | string | 是 | 输入文件路径 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称 |
| `--batch-size`, `-b` | int | 否 | 每批插入的行数 |
| `--no-header` | bool | 否 | 文件没有表头行 |
| `--columns` | string | 否 | 逗号分隔的列名（隐含 --no-header） |
| `--delimiter` | string | 否 | 强制指定 CSV 分隔符 |
| `--sheet` | string | 否 | 工作簿中的工作表 |
| `--encoding` | string | 否 | 文件编码（默认 utf-8-sig） |
| `--dry-run` | bool | 否 | 只预览字段映射，不写入 |

### `opennavicat data sync`

执行数据同步：通过 INSERT/UPDATE/DELETE 让目标与源保持一致。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `source` | string | 是 | 源表（格式：conn:db.table） |
| `target` | string | 是 | 目标表（格式：conn:db.table） |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--dry-run`, `--execute` | bool | 否 | 仅预览（默认即试运行） |

---

## `opennavicat init`

交互式初始化向导

### `opennavicat init`

交互式初始化向导

_该命令没有参数或选项。_

---

## `opennavicat mcp`

通过 MCP 把这些数据库提供给 AI 客户端

### `opennavicat mcp approvals approve`

在阅读其语句后批准一条待处理请求。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `approval_id` | string | 是 | 审批 ID |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--by` | string | 否 | 审批人名称（默认：操作系统用户） |
| `--note` | string | 否 | 说明为何这是安全的 |
| `--yes`, `-y` | bool | 否 | 跳过确认提示 |

### `opennavicat mcp approvals deny`

拒绝一条待处理请求。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `approval_id` | string | 是 | 审批 ID |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--by` | string | 否 | 审批人名称（默认：操作系统用户） |
| `--note` | string | 否 | 说明为何拒绝 |

### `opennavicat mcp approvals list`

列出审批请求（默认列出待处理队列）。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--status`, `-s` | string | 否 | 取值为 pending、approved、denied、expired、consumed 之一，或 'all' |
| `--limit`, `-n` | int | 否 | - |
| `--json` | bool | 否 | 机器可读的输出 |

### `opennavicat mcp approvals show`

完整显示某一条请求。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `approval_id` | string | 是 | 审批 ID，例如 apr_1a2b3c |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--json` | bool | 否 | - |

### `opennavicat mcp approvals watch`

监视队列，出现新的待处理请求时立即打印。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--interval` | <floatrange x>=0.5> | 否 | 每 N 秒轮询一次 |

### `opennavicat mcp serve`

通过 stdio 提供 MCP 工具，直到客户端断开连接。服务器自身不持有连接：客户端用 ``open_session`` 工具开启会话，这些会话的生命周期与本进程相同。写入操作不会凭客户端的说法直接执行 —— 它们会生成一条审批请求，由人用 ``opennavicat mcp approvals`` 决定。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--access` | string | 否 | 客户端可申请的最大权限：'read' 只执行查询，'safe-write' 追加行级写入，'full' 追加破坏性操作。客户端无法自行放宽，本参数也不能：策略中的 maxTier 会叠加生效。 |
| `--transport` | string | 否 | stdio（v1 中唯一支持的方式） |
| `--policy` | string | 否 | 要执行的策略文件（默认：从当前目录向上查找 .opennavicat/policy.json，再找用户配置目录） |

---

## `opennavicat migrate`

可审查的变更：规划、审查、应用、回滚

### `opennavicat migrate apply`

执行已审查的迁移，逐条语句执行，失败即停止。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `migration_id` | string | 是 | 迁移 ID |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 要执行的连接 |
| `--dir` | string | 否 | - |
| `--dry-run` | bool | 否 | 只显示计划，不执行任何操作 |
| `--yes`, `-y` | bool | 否 | 跳过确认提示 |
| `--by` | string | 否 | 执行人（默认：操作系统用户） |
| `--json` | bool | 否 | - |

### `opennavicat migrate list`

列出已规划、已应用与已回滚的迁移。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--status`, `-s` | string | 否 | 取值为 planned、applied、rolled-back 之一 |
| `--limit`, `-n` | int | 否 | - |
| `--dir` | string | 否 | - |
| `--json` | bool | 否 | - |

### `opennavicat migrate plan`

写一个迁移文件，以及审查者会看到的附属记录。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--file`, `-f` | string | 否 | 要规划的 SQL 脚本 |
| `--sql`, `-s` | string | 否 | 要规划的 SQL 文本 |
| `--name`, `-n` | string | 否 | 迁移 ID 用的简短标识 |
| `--conn`, `-c` | string | 否 | 本次变更针对的连接 |
| `--database`, `-d` | string | 否 | 本次变更针对的数据库 |
| `--down-file` | string | 否 | 一并保存的回滚脚本 |
| `--notes` | string | 否 | 做这次变更的原因 |
| `--dir` | string | 否 | 覆盖默认的迁移目录 |
| `--by` | string | 否 | 作者（默认：操作系统用户） |

### `opennavicat migrate review`

逐条显示变更语句，并说明是否仍与记录一致。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `migration_id` | string | 是 | 迁移 ID |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--dir` | string | 否 | - |

### `opennavicat migrate rollback`

执行规划该变更时写下的 down 脚本。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `migration_id` | string | 是 | 迁移 ID |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | - |
| `--dir` | string | 否 | - |
| `--dry-run` | bool | 否 | - |
| `--yes`, `-y` | bool | 否 | - |
| `--by` | string | 否 | - |

### `opennavicat migrate show`

打印某一条迁移及其审查记录。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `migration_id` | string | 是 | 迁移 ID |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--dir` | string | 否 | - |
| `--json` | bool | 否 | - |

---

## `opennavicat plugin`

插件安装、信任与生命周期管理

### `opennavicat plugin disable`

停用一个插件，但不卸载。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `plugin_id` | string | 是 | 插件 ID |

### `opennavicat plugin enable`

启用一个已停用的插件。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `plugin_id` | string | 是 | 插件 ID |

### `opennavicat plugin info`

显示某个已安装插件的清单、权限与信任记录。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `plugin_id` | string | 是 | 插件 ID，例如 com.example.demo |

### `opennavicat plugin inspect`

显示包的清单与权限，但**不信任**它。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `package` | string | 是 | .onvpkg 文件路径 |

### `opennavicat plugin install`

校验并安装一个已签名的插件包。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `package` | string | 是 | .onvpkg 文件路径 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--dry-run` | bool | 否 | 只校验，不写入任何文件 |

### `opennavicat plugin key-add`

信任一个插件签名公钥。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `public_key` | string | 是 | Base64 编码的 Ed25519 公钥 |

### `opennavicat plugin key-list`

列出受信任的插件签名公钥。

_该命令没有参数或选项。_

### `opennavicat plugin key-remove`

取消对一个公钥的信任（已安装的插件保持安装）。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `fingerprint` | string | 是 | 要移除的指纹 |

### `opennavicat plugin keygen`

生成一对新的 Ed25519 密钥，用于给插件签名。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--output`, `-o` | string | 否 | 将密钥对写入此处 |

### `opennavicat plugin list`

列出已安装的插件。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--format`, `-f` | string | 否 | 输出格式：table\|json\|csv |

### `opennavicat plugin uninstall`

卸载一个插件（若有其他插件依赖它则拒绝）。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `plugin_id` | string | 是 | 要移除的插件 ID |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--force` | bool | 否 | 同时移除依赖它的插件 |

### `opennavicat plugin verify`

按签名清单中的摘要重新校验已安装的文件。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `plugin_id` | string | 是 | 要校验的插件 ID |

---

## `opennavicat policy`

显示、校验与创建访问策略

### `opennavicat policy explain`

用日常语言说明该策略允许做什么。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--path` | string | 否 | 策略文件（默认：自动发现） |

### `opennavicat policy init`

为当前仓库写一份带注释的入门策略。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--path` | string | 否 | 写入位置（默认：./.opennavicat） |
| `--force`, `-f` | bool | 否 | 覆盖已存在的文件 |

### `opennavicat policy show`

以 JSON 打印当前生效的策略，并说明它的来源。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--path` | string | 否 | 策略文件（默认：自动发现） |

### `opennavicat policy validate`

解析策略，若不可用则以非零码退出。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--path` | string | 否 | 策略文件（默认：自动发现） |

---

## `opennavicat query`

SQL 查询执行与自然语言查询

### `opennavicat query explain`

显示一条 SQL 查询的 EXPLAIN 执行计划。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `sql` | string | 是 | 要分析执行计划的 SQL |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称 |
| `--format`, `-f` | string | 否 | 执行计划格式：text\|json |

### `opennavicat query file`

执行一个 .sql 文件。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `path` | string | 是 | SQL 文件路径 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称 |

### `opennavicat query history`

显示最近的查询历史。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--limit`, `-l` | int | 否 | 显示的最近查询条数 |

### `opennavicat query nl`

自然语言 → SQL → 执行 —— 用日常语言描述你要查什么。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `description` | string | 是 | 用自然语言描述你想要的数据 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称 |
| `--format`, `-f` | string | 否 | 输出格式：table\|json\|csv |
| `--show-sql`, `-s`, `--hide-sql`, `-S` | bool | 否 | 显示生成的 SQL |

### `opennavicat query run`

执行一条 SQL 语句并显示结果。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `sql` | string | 是 | 要执行的 SQL 语句 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称（省略则用当前激活连接） |
| `--format`, `-f` | string | 否 | 输出格式：table\|json\|csv |
| `--limit`, `-l` | int | 否 | 结果行数上限（0 表示不限） |
| `--show-sql`, `-s` | bool | 否 | 显示实际执行的 SQL |

### `opennavicat query stream`

分页执行查询并显示结果（大数据集采用流式处理）。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `sql` | string | 是 | 要执行的 SQL 语句 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称（省略则用当前激活连接） |
| `--chunk-size`, `-n` | int | 否 | 每批行数 |

---

## `opennavicat schema`

数据库结构管理与设计

### `opennavicat schema create`

根据 DDL 新建一张表。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `name` | string | 是 | 表名（格式：db.table） |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--ddl`, `-d` | string | 否 | CREATE TABLE DDL 语句（或改用 --file） |
| `--file`, `-f` | string | 否 | 包含 DDL 的 SQL 文件 |
| `--conn`, `-c` | string | 否 | 连接名称 |
| `--preview`, `-p` | bool | 否 | 仅预览，不执行 |

### `opennavicat schema databases`

列出服务器上的全部数据库。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称 |
| `--format`, `-f` | string | 否 | 输出格式：table\|json\|csv |

### `opennavicat schema design`

AI 驱动的数据库结构设计 —— 描述需求，直接得到 DDL。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `description` | string | 是 | 用日常语言描述你的数据库需求 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称（可选，用于部署） |
| `--deploy`, `-d` | bool | 否 | 设计完成后部署到数据库 |
| `--preview`, `--no-preview` | bool | 否 | 部署前先预览 |

### `opennavicat schema diff`

比较两个数据库的结构差异（完整结构比对）。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `source` | string | 是 | 源数据库（格式：db.table 或 db） |
| `target` | string | 是 | 目标数据库 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称（源与目标共用） |
| `--target-conn` | string | 否 | 目标连接名称（默认与源相同） |
| `--detail`, `-d` | bool | 否 | 显示到列/索引/外键级别的细节 |

### `opennavicat schema list`

列出某个数据库中的全部表、视图与例程。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `database` | string | 是 | 数据库名称 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称 |
| `--format`, `-f` | string | 否 | 输出格式：table\|json\|csv |

### `opennavicat schema show`

显示表或视图的结构详情。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `table` | string | 是 | 表名（格式：db.table） |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称 |
| `--ddl`, `-d` | bool | 否 | 显示 CREATE TABLE 语句 |

### `opennavicat schema snapshot`

导出完整结构 DDL —— 便于用 git 做版本管理（Database as Code）。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `database` | string | 是 | 数据库名称 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn` | string | 否 | 连接名称 |
| `--output` | string | 否 | 输出文件 |

### `opennavicat schema sync`

将结构从源同步到目标（完整结构比对）。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `source` | string | 是 | 源数据库（格式：db.table 或 db） |
| `target` | string | 是 | 目标数据库 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--conn`, `-c` | string | 否 | 连接名称 |
| `--target-conn` | string | 否 | 目标连接名称（默认与源相同） |
| `--apply`, `-a` | bool | 否 | 把变更应用到目标 |
| `--preview`, `--no-preview` | bool | 否 | 应用前先预览变更 |

---

## `opennavicat snippet`

管理可复用的 SQL 片段

### `opennavicat snippet add`

新增一条 SQL 片段。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `name` | string | 是 | 片段名称 |
| `sql` | string | 是 | SQL 文本 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--desc`, `-d` | string | 否 | 可选的说明 |

### `opennavicat snippet list`

列出全部已保存的 SQL 片段。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--format`, `-f` | string | 否 | 输出格式：table\|json\|csv |

### `opennavicat snippet remove`

按 ID 移除一条 SQL 片段。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `snippet_id` | int | 是 | 要移除的片段 ID |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--force`, `-f` | bool | 否 | 跳过确认直接移除 |

### `opennavicat snippet show`

按 ID 显示片段的完整内容。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `snippet_id` | int | 是 | 片段 ID |

---

## `opennavicat sql`

SQL 方言翻译与优化

### `opennavicat sql optimize`

通过 AST 级变换优化 SQL。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `sql` | string | 是 | 要优化的 SQL 语句 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--dialect`, `-d` | string | 否 | 数据库方言 |

### `opennavicat sql translate`

在 MySQL 与 PostgreSQL 方言之间翻译 SQL。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `sql` | string | 是 | 要翻译的 SQL 语句 |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--from`, `-f` | string | 否 | 源方言（mysql、postgresql） |
| `--to`, `-t` | string | 否 | 目标方言（mysql、postgresql） |

---

## `opennavicat template`

社区模板与入门项目

### `opennavicat template generate`

生成一个社区模板文件。

**位置参数**

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `name` | string | 是 | 模板名称（见 'template list'） |

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--output`, `-o` | string | 否 | 输出目录 |

### `opennavicat template list`

列出可用的社区模板。

_该命令没有参数或选项。_

---

## `opennavicat update`

检查、下载与安装更新

### `opennavicat update check`

检查发布源上是否有新版本。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--json` | bool | 否 | 打印机器可读的 JSON |
| `--allow-prerelease` | bool | 否 | 接受 beta / 候选发布版本 |
| `--skip-ignored`, `--include-ignored` | bool | 否 | 遵守已忽略版本的设置 |

### `opennavicat update config`

查看或修改程序的更新偏好。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--auto-check`, `--no-auto-check` | bool | 否 | GUI 启动时检查更新 |
| `--auto-download`, `--no-auto-download` | bool | 否 | 在后台下载可用的更新 |
| `--manifest-url` | string | 否 | 使用私有 HTTPS 更新源（留空恢复默认） |

### `opennavicat update download`

下载并校验适用于当前平台的更新包。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--output`, `-o` | string | 否 | 下载文件的存放目录 |
| `--allow-prerelease` | bool | 否 | 接受 beta / 候选发布版本 |

### `opennavicat update ignore`

在检查更新时跳过某个版本，直到取消该设置。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--version` | string | 否 | 要忽略的版本（默认：发布源上的最新版本） |
| `--clear` | bool | 否 | 停止忽略任何版本 |

### `opennavicat update install`

下载、校验并安装最新版本。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--yes`, `-y` | bool | 否 | 不再询问确认 |
| `--restart` | bool | 否 | 替换可执行文件后重新启动 OpenNavicat |
| `--allow-prerelease` | bool | 否 | 接受 beta / 候选发布版本 |

### `opennavicat update status`

显示更新配置、上次检查结果与已缓存的下载。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--json` | bool | 否 | 打印机器可读的 JSON |

---

## `opennavicat workspace`

仓库中提交的 .opennavicat 目录：策略与迁移

### `opennavicat workspace init`

初始化可提交的工作区：策略 + 迁移目录 + 本 README。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--dir` | string | 否 | 目录（默认：最近的 .opennavicat） |
| `--force`, `-f` | bool | 否 | 覆盖已存在的策略 |

### `opennavicat workspace status`

报告工作区内容，以及审计链是否完整。

**选项**

| 选项 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `--dir` | string | 否 | 目录（默认：最近的 .opennavicat） |

---

_由 `scripts/gen_docs.py` 生成；本文件过期时 CI 会失败。_
