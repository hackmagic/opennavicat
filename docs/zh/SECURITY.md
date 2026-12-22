# 安全设计文档

> 版本: 0.10.2 | 更新: 2026-12-20

## 1. 安全原则

| 原则 | 说明 |
|------|------|
| **最小权限** | 使用连接数据库时建议使用最低必要权限的账号 |
| **传输加密** | 所有网络传输支持 SSH/SSL 加密 |
| **存储加密** | 敏感信息 (密码) 使用 Fernet 加密存储（口令列带 `enc:v1:` 标记） |
| **参数化查询** | 所有用户输入通过参数化查询，杜绝 SQL 注入 |
| **密钥本地化** | 加密密钥由本地机器标识派生，不通过网络传输 |
| **无遥测** | 不上传任何用户数据、查询日志或统计信息 |

## 2. 密码存储

### 加密方案

```
用户密码
    ↓
cryptography.Fernet (AES-128-CBC + HMAC-SHA256)
    ↓
PBKDF2HMAC (SHA-256, 100000 iterations)
    ↓
机器标识 (COMPUTERNAME / hostname)
    ↓
加密密文 → SQLite (local_config.connections.password, 标记 enc:v1:)
```

连接库与 SSH 口令在写入 `local_config` 时即以该方案加密（`enc:v1:` 前缀区分密文与旧明文），
旧库里的明文口令在打开数据库时原地迁移，迁移幂等。

### 代码实现

```python
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

def _get_machine_key() -> bytes:
    machine_id = os.environ.get("COMPUTERNAME", "default").encode()
    salt = b"opennavicat-salt-v1"
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=100000)
    return base64.urlsafe_b64encode(kdf.derive(machine_id))

_cipher = Fernet(_get_machine_key())

def encrypt_password(plaintext: str) -> str:
    return _cipher.encrypt(plaintext.encode()).decode()

def decrypt_password(ciphertext: str) -> str:
    return _cipher.decrypt(ciphertext.encode()).decode()
```

**安全边界**:
- 密钥文件存储在 `APPDATA/OpenNavicat/data/.machine_key`
- 更换机器后无法解密原机器存储的密码
- 解密仅在内存中进行，不落盘

## 3. 传输安全

### 3.1 SSH 隧道

```
┌──────────┐    SSH Encrypted     ┌──────────┐    MySQL Protocol    ┌──────────┐
│ OpenNav  │ ────────────────────→│ Bastion  │ ────────────────────→│ DB       │
│ (Client) │    Port 22           │ (Jump)   │    Port 3306         │ (Server) │
└──────────┘                      └──────────┘                      └──────────┘
     │                                  │
     │ Local Forward                    │
     │ 127.0.0.1:33060 → db:3306         │
```

实现: `dal/ssh_tunnel.py` — 使用 paramiko 的 `request_port_forward`

支持的认证方式:
- 密码认证
- RSA 私钥认证
- AutoAddPolicy (自动接受未知主机密钥)

### 3.2 SSL/TLS

MySQL 原生 SSL 连接配置:

```python
conn_info.use_ssl = True
conn_info.ssl_ca = "/path/to/ca.pem"
conn_info.ssl_cert = "/path/to/client-cert.pem"
conn_info.ssl_key = "/path/to/client-key.pem"
```

aiomysql 底层通过 PyMySQL 的 SSL Context 建立加密连接。

### 3.3 SSH + SSL 叠加

允许同时使用 SSH 隧道和 SSL 加密，实现双层传输加密。

## 4. SQL 注入防护

所有用户输入通过 **参数化查询** 传入：

```python
# ✅ 安全: 参数化
await cur.execute("SELECT * FROM users WHERE email = %s", (user_input,))

# ❌ 危险: 字符串拼接
await cur.execute(f"SELECT * FROM users WHERE email = '{user_input}'")
```

aiomysql/pymysql 原生支持 `%s` 占位符的参数化查询。

## 5. 连接安全

### 连接池管理

```python
class ConnectionPool:
    _connectors: dict[str, BaseConnector]  # connection_id → connector
    _tunnels: dict[str, SSHTunnel]         # connection_id → tunnel

    def close(self, connection_id: str):
        # 先关闭数据连接
        connector = self._connectors.pop(connection_id, None)
        # 再关闭 SSH 隧道
        tunnel = self._tunnels.pop(connection_id, None)
        tunnel.close()
```

断开顺序: 数据库连接 → SSH 隧道，确保资源完全释放。

## 6. 本地存储安全

| 存储内容 | 存储位置 | 加密 |
|----------|----------|------|
| 连接配置 | `APPDATA/OpenNavicat/data/connections.sqlite` | 密码字段加密 |
| 应用设置 | `APPDATA/OpenNavicat/settings.json` | 不加密 (不含敏感信息) |
| 查询历史 | SQLite `settings` 表 | 不加密 (用户可配置清除) |
| 加密密钥 | `APPDATA/OpenNavicat/data/.machine_key` | 文件系统权限保护 |

## 7. AI 安全

| 风险 | 防护措施 |
|------|----------|
| 敏感数据泄露给 LLM | Schema Context 仅含表名/列名/类型，不含数据 |
| SQL 注入通过 AI 生成 | 生成的 SQL 仍然经由参数化查询执行 |
| API Key 泄露 | 通过环境变量注入，不持久化到配置文件 |
| 第三方 AI 服务不可用 | 自动降级: 提供明确的错误提示，不静默失败 |

AI Service 发送给 LLM 的内容:
- ✅ 表名、列名、数据类型
- ❌ 实际数据行
- ❌ 密码/密钥
- ❌ 数据库连接信息

## 8. Agent 写操作治理（策略 / 审批 / 审计）

MCP 把数据库暴露给 AI 客户端，因此“模型说自己确认过了”不能作为放行依据。
写操作走三段式：**策略决定能不能做，人工审批决定这一次做不做，审计证明做过什么**。

### 8.1 策略即代码

策略是一个 JSON 文档，MCP 服务端、CLI 和 GUI 读同一份，可随仓库提交到 Git：

```
.opennavicat/policy.json          # 从当前目录向上自动发现
$OPENNAVICAT_POLICY              # 显式覆盖（CI、多环境）
```

```json
{
  "version": 1,
  "defaultTier": "read",
  "maxTier": "safe-write",
  "readOnlyDatabases": ["prod*"],
  "deniedTables": ["*.secrets", "app.audit_*"],
  "requireApproval": ["write", "high-risk"],
  "limits": { "rowLimit": 200, "timeoutSeconds": 15 },
  "maskResults": true,
  "approvalTtlSeconds": 900
}
```

| 字段 | 作用 |
|------|------|
| `defaultTier` | 调用方不指定 tier 时的默认权限 |
| `maxTier` | 权限上限；与 `mcp serve --access` 取更窄者 |
| `readOnlyDatabases` | 命中的库只允许读，写操作直接被拒 |
| `deniedTables` | 命中的表在元数据、查询、执行计划中一律不可见 |
| `requireApproval` | 哪些风险等级需要人工审批（`read` 永远不需要） |
| `limits` | 返回行数上限与语句超时 |
| `maskResults` | 结果集中疑似个人信息的列默认打码 |
| `approvalTtlSeconds` | 审批有效期，过期即失效 |

**失败即拒绝**：未知键、未知 tier、非法版本号都报 `ONV-SEC-002` 并拒绝启动，
不做“尽量解析”——策略写错时必须让人发现，而不是悄悄放宽。

```bash
opennavicat policy init            # 生成带注释的模板
opennavicat policy validate        # 解析失败则退出码非 0，可放进 CI
opennavicat policy explain         # 用大白话说明当前生效的规则
opennavicat policy show --json
```

### 8.2 人工审批（MCP 写操作）

危险操作**不会**因为调用方传了 `confirm=true` 就执行。工具签名里没有这个参数：

1. 模型调用 `execute_query`，风险等级落在 `requireApproval` 里 → 服务端写入一条
   *pending* 审批，返回 `error.code = ONV-SEC-003` 和 `approval.id`，SQL 未执行。
2. 人在自己的终端读这条 SQL 并决定：

   ```bash
   opennavicat mcp approvals list            # 待办队列
   opennavicat mcp approvals show apr_1a2b3c # 完整语句、风险、原因、过期时间
   opennavicat mcp approvals approve apr_1a2b3c --by alice --note "已核对索引"
   opennavicat mcp approvals deny apr_1a2b3c --note "应走迁移"
   opennavicat mcp approvals watch           # 盯着队列，有新请求就打印
   ```

3. 模型用同一个语句 + `approval_id` 重试，服务端校验后才执行。

一条审批绑定四件事，任一不符即拒绝（`ONV-SEC-004`）：

| 绑定项 | 说明 |
|--------|------|
| 连接 | 只能在创建它的连接上使用 |
| SQL 指纹 | SHA-256（忽略空白与结尾分号），换语句即失效 |
| 有效期 | 默认 15 分钟，过期作废 |
| 单次使用 | 消费后状态变为 `consumed`，不可重放 |

校验失败不会“烧掉”审批（除了过期），所以填错连接或语句可以改正后重试。
状态机：`pending → approved → consumed`，或 `pending → denied` / `pending → expired`。
审批队列是 SQLite 文件，MCP 进程与 CLI 进程共享同一个文件，批准无需重启服务。

### 8.3 只读默认

- 工具默认 tier 为 `read`；`dry_run=true` 在任何 tier 都放行且不改变数据。
- `explain_query` 只接受被分类为 `read` 的语句——`EXPLAIN ANALYZE` 会真正执行，
  放行写语句等于绕过审批队列，因此在交给引擎之前就拦下。
- `server_diagnostics` 的每条语句都是只读，且分段执行：某一段没权限只让该段失败。

### 8.4 审计日志

每次工具调用（含被拒绝的）都写一条事件到 SQLite，按 `seq` 递增并以
`prev_hash` 串联 SHA-256 哈希链，改动或删除历史行都会被 `audit verify` 发现：

```bash
opennavicat audit list --action execute_query
opennavicat audit show evt_1a2b3c
opennavicat audit verify            # 链完整则 0，否则指出第一个坏掉的 seq
opennavicat audit export audit.jsonl --format jsonl
```

记录字段：谁发起（`actor`）、计划什么（工具名 + 语句）、策略判决
（`allowed`/`denied`/`approval-required`/`approved`/`executed`/`dry-run`）、
实际执行结果、返回或影响行数、耗时、谁批准、失败错误码与原因。

**脱敏**：语句与错误详情经 `redact()` 处理（密码、token、连接串），
SQL 文本截断到固定长度，审计只记录行数不记录行内容，导出文件不含结果集。

### 8.5 可审阅的迁移

`migrate` 把“一次变更”变成 Git 里的文件，让人审阅的就是最终要跑的东西：

```
.opennavicat/migrations/<id>.sql       # 变更本体
.opennavicat/migrations/<id>.json      # 复核记录：校验和、逐条风险、目标、history
.opennavicat/migrations/<id>.down.sql  # 可选回滚脚本
```

| 保证 | 做法 |
|------|------|
| 审阅的就是执行的 | `apply` 先重算 SQL 的 SHA-256 并与 sidecar 比对，不一致直接拒绝 |
| 只跑一次 | 状态为 `applied` 再次 `apply` 被拒绝，必须新写一条 |
| 与 MCP 同策略 | 每条语句在第一条执行之前过 `maxTier` / `readOnlyDatabases` / `deniedTables` |
| 失败可见 | 逐条执行，遇错即停；`history` 与审计记录执行到第几条、哪条失败 |
| 不留错误印象 | 明确**不承诺原子性**：MySQL / Oracle 的部分 DDL 隐式提交，回滚脚本必须在 `plan` 阶段写好 |

`migrate apply --dry-run` 不需要连接，可用于 CI 校验“这条迁移在当前策略下能不能跑”。

## 9. 审计与日志

| 日志类型 | 内容 | 安全级别 |
|----------|------|----------|
| 连接日志 | 连接时间、用户、主机 (不记录密码) | INFO |
| 查询日志 | SQL 语句 (可配置关闭) | DEBUG |
| 错误日志 | 错误信息 (可能包含 SQL) | WARNING |
| AI 日志 | 发送给 LLM 的内容摘要 | DEBUG |

所有日志默认输出到 stderr，不自动落盘。

## 10. 供应链安全

| 依赖 | 版本锁定 | 说明 |
|------|----------|------|
| poetry.lock | ✅ 推荐 | 锁定所有传递依赖版本 |
| pyproject.toml | ✅ 版本范围 | 指定主版本号，接受修复版本 |
| CI/CD 依赖扫描 | 📋 计划 | 集成 pip-audit 或 safety |

## 11. 安全清单 (Checklist)

- [ ] 密码使用 Fernet 加密存储
- [ ] 数据库连接使用 SSH/SSL 加密
- [ ] 所有用户输入使用参数化查询
- [ ] AI 请求不包含实际数据
- [ ] 日志不包含密码/密钥
- [ ] 加密密钥不通过网络传输
- [ ] 连接资源及时释放 (close on disconnect)
- [ ] CI/CD 流水线中包含依赖安全扫描
- [ ] MCP 写操作经过人工审批，且审批绑定连接、SQL 指纹与有效期
- [ ] 策略文件已提交到仓库，并用 `opennavicat policy validate` 在 CI 中校验
- [ ] `opennavicat audit verify` 在发布或巡检时通过
