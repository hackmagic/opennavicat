# 受保护批量操作

OpenNavicat 的批量规划器把一次导入、更新、删除或多步数据对账写成一份不可变的计划（plan）。计划未经审核、且在策略要求时未经人工审批之前，不会触碰数据库。CLI、MCP 服务与 AI Agent 的规划工具使用同一套引擎。

## 工作流

```text
recipe ──► plan（校验 + 校验和 + 预览行）
             │
             ├─► preview / show       检查 SQL 与逐行错误
             ├─► request approval     策略要求人工审批时
             └─► apply（已审批计划）  受控执行 + 快照
```

1. **Plan（规划）** — 校验配方（recipe），解析目标连接与引擎，读取并规范化数据源，生成预览 SQL，计算 SHA-256 校验和，并把计划持久化到本地数据目录。
2. **Preview（预览）** — 重新生成前几行数据与完整语句，供操作者核对列映射、转换规则、SQL 方言与错误。
3. **Approve（审批）** — 高风险写入遵循工作区策略。待审批记录与计划 ID 及校验和绑定，计划或源文件一旦变更即失效（`ONV-BAT-004`）。
4. **Apply（执行）** — 异步运行，带进度、可取消、逐行错误记录与审计条目；更新与删除操作可选用执行前快照（before-image）。

## 内置模板

| 模板 | 用途 |
|------|------|
| `data.import` | 读取 CSV/TSV/JSON/JSONL/XLSX/Parquet，映射列、应用转换，然后插入、upsert、更新或删除行 |
| `user.import` | 按 `id`/`username` upsert 用户；密码值默认做哈希，除非 `hash_password` 为 false |
| `relation.bind_parent_student` | 从花名册 upsert 家长/学生关系 |
| `notice.add_remove_students` | 在一份受审核的计划中新增和移除通知接收人 |
| `agenda.add_remove_students` | 在一份受审核的计划中新增和移除议程参与人 |
| `course_plan.update_lessons_sync` | 按 `course_plan_id` + `lesson_no` upsert 课时 |
| `library.import_books` | 按 ISBN upsert 图书，支持列映射 |
| `library.cancel_stocks` | 按 `book_id` 把库存行更新为已取消状态 |
| `checklist.reconcile_payment` | 用支付状态/回执值更新清单行 |

查看模板的字段与示例：

```bash
opennavicat batch templates
opennavicat batch templates --template user.import
```

## 配方格式

配方是 JSON 或 YAML。`rows` 可以是内联对象；`source` 指向本地文件。`mapping` 表示**目标列 → 源列**的映射。

```json
{
  "template": "user.import",
  "table": "users",
  "source": "users.csv",
  "keys": ["id"],
  "mapping": {"id": "student_id", "username": "login", "password": "pwd"},
  "transform": {"role": {"type": "constant", "value": "student"}}
}
```

支持的选项包括 `mode`（`insert`、`upsert`、`insert_ignore`、`update`、`delete`）、用于行定位的 `keys`/`where`、`transform`、`batch_size`、`snapshot`、`on_error`、防护项 `guards`（`max_affected_rows`、`require_where`、租户范围与允许的表），以及文件导入选项 `format`、`delimiter`、`encoding`、`sheet`、`header`。

## CLI

```bash
opennavicat batch templates
opennavicat batch plan --conn mydb --file recipe.json
opennavicat batch show <plan-id>
opennavicat batch preview <plan-id> --limit 10
opennavicat batch apply <plan-id>            # 需要审批时输出待审批请求
opennavicat batch apply <plan-id> --approval-id <approval-id> --approver alice
opennavicat batch status <plan-id>
opennavicat batch cancel <plan-id>
```

任何命令加 `--json` 可得到机器可读输出。`apply --detach` 在任务入队后即返回。

## MCP 与 AI Agent

MCP 服务暴露六个批量工具：`batch_templates`、`batch_plan`、`batch_preview`、`batch_apply`、`batch_status`、`batch_cancel`。`batch_apply` 自身永远不会授予审批；没有有效的人工审批时，它返回 `approval-required` 与待审批请求 ID。

AI Agent 可以调用 `batch_templates`、`batch_plan`、`batch_status` 来准备和检查计划，但无法调用 `batch_apply`；必须由人审核计划、批准并从 CLI 或 MCP 执行。

## 防护与失败行为

- **计划完整性** — 每份持久化计划都带有覆盖配方、连接上下文与已准备操作的校验和；执行前会拒绝被改动过的计划文件。
- **源完整性** — 文件数据源在规划时记录 SHA-256 摘要；文件被改动或缺失时以 `ONV-BAT-004` 失败。
- **机密信息** — 密码类取值在计划与预览持久化之前先做掩码；用户密码只存哈希、永不回显。
- **审批绑定** — 审批与计划及其校验和绑定，无法挪用到其他计划上。
- **行数上限** — 规划与执行阶段都会强制 `max_affected_rows`，防止意外的批量更新。
- **快照** — 更新/删除操作可以在改动前记录命中行，存放在计划的快照目录下。
- **错误与取消** — 逐行失败会记录行号与错误码；排队中或运行中的计划可以取消，并回报最终状态。

## 相关文档

- [CLI 参考手册（英文）](../CLI_REFERENCE.md) — 自动生成的命令语法
- [安全设计](SECURITY.md) — 策略、审批与审计
- [程序更新](UPDATES.md) — 更新源与发布签名
