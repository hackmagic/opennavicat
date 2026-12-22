# Security Design Document

> Version: 0.10.2 | Updated: 2026-12-20

## 1. Security Principles

| Principle | Description |
|------|------|
| **Least privilege** | When connecting to databases, it is recommended to use an account with the minimum necessary permissions |
| **Transport encryption** | All network transport supports SSH/SSL encryption |
| **Storage encryption** | Sensitive information (passwords) is stored encrypted with Fernet (password columns carry the `enc:v1:` marker) |
| **Parameterized queries** | All user input goes through parameterized queries, eliminating SQL injection |
| **Key localization** | The encryption key is derived from the local machine identifier and is never transmitted over the network |
| **No telemetry** | No user data, query logs, or statistics are uploaded |

## 2. Password Storage

### Encryption Scheme

```
User password
    ↓
cryptography.Fernet (AES-128-CBC + HMAC-SHA256)
    ↓
PBKDF2HMAC (SHA-256, 100000 iterations)
    ↓
Machine identifier (COMPUTERNAME / hostname)
    ↓
Encrypted ciphertext → SQLite (local_config.connections.password, marked enc:v1:)
```

Connection and SSH passwords are already encrypted with this scheme when written to `local_config` (the `enc:v1:` prefix distinguishes ciphertext from legacy plaintext),
plaintext passwords in legacy databases are migrated in place when the database is opened, and the migration is idempotent.

### Code Implementation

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

**Security boundary**:
- The key file is stored at `APPDATA/OpenNavicat/data/.machine_key`
- After switching machines, passwords stored on the original machine cannot be decrypted
- Decryption is performed only in memory and never touches disk

## 3. Transport Security

### 3.1 SSH Tunnel

```
┌──────────┐    SSH Encrypted     ┌──────────┐    MySQL Protocol    ┌──────────┐
│ OpenNav  │ ────────────────────→│ Bastion  │ ────────────────────→│ DB       │
│ (Client) │    Port 22           │ (Jump)   │    Port 3306         │ (Server) │
└──────────┘                      └──────────┘                      └──────────┘
     │                                  │
     │ Local Forward                    │
     │ 127.0.0.1:33060 → db:3306         │
```

Implementation: `dal/ssh_tunnel.py` — uses paramiko's `request_port_forward`

Supported authentication methods:
- Password authentication
- RSA private key authentication
- AutoAddPolicy (automatically accepts unknown host keys)

### 3.2 SSL/TLS

MySQL native SSL connection configuration:

```python
conn_info.use_ssl = True
conn_info.ssl_ca = "/path/to/ca.pem"
conn_info.ssl_cert = "/path/to/client-cert.pem"
conn_info.ssl_key = "/path/to/client-key.pem"
```

Under the hood, aiomysql establishes the encrypted connection through PyMySQL's SSL Context.

### 3.3 SSH + SSL Layering

Using the SSH tunnel and SSL encryption simultaneously is allowed, achieving two-layer transport encryption.

## 4. SQL Injection Protection

All user input is passed in through **parameterized queries**:

```python
# ✅ Safe: parameterized
await cur.execute("SELECT * FROM users WHERE email = %s", (user_input,))

# ❌ Dangerous: string concatenation
await cur.execute(f"SELECT * FROM users WHERE email = '{user_input}'")
```

aiomysql/pymysql natively support parameterized queries with `%s` placeholders.

## 5. Connection Security

### Connection Pool Management

```python
class ConnectionPool:
    _connectors: dict[str, BaseConnector]  # connection_id → connector
    _tunnels: dict[str, SSHTunnel]         # connection_id → tunnel

    def close(self, connection_id: str):
        # Close the data connection first
        connector = self._connectors.pop(connection_id, None)
        # Then close the SSH tunnel
        tunnel = self._tunnels.pop(connection_id, None)
        tunnel.close()
```

Disconnect order: database connection → SSH tunnel, ensuring resources are fully released.

## 6. Local Storage Security

| Stored Content | Storage Location | Encryption |
|----------|----------|------|
| Connection configuration | `APPDATA/OpenNavicat/data/connections.sqlite` | Password fields encrypted |
| Application settings | `APPDATA/OpenNavicat/settings.json` | Not encrypted (contains no sensitive information) |
| Query history | SQLite `settings` table | Not encrypted (user-configurable clearing) |
| Encryption key | `APPDATA/OpenNavicat/data/.machine_key` | Protected by filesystem permissions |

## 7. AI Security

| Risk | Mitigation |
|------|----------|
| Sensitive data leaked to the LLM | Schema Context contains only table names/column names/types, no data |
| SQL injection through AI generation | Generated SQL is still executed through parameterized queries |
| API key leakage | Injected via environment variables, not persisted to config files |
| Third-party AI service unavailable | Automatic degradation: provide a clear error message, never fail silently |

What the AI Service sends to the LLM:
- ✅ Table names, column names, data types
- ❌ Actual data rows
- ❌ Passwords/keys
- ❌ Database connection information

## 8. Agent Write-Operation Governance (Policy / Approval / Audit)

MCP exposes the database to AI clients, so “the model says it has confirmed” cannot serve as grounds for letting an operation through.
Write operations follow a three-stage flow: **policy decides whether it can be done at all, human approval decides whether it is done this time, and audit proves what was done**.

### 8.1 Policy as Code

The policy is a JSON document; the MCP server, CLI, and GUI all read the same copy, and it can be committed to Git with the repository:

```
.opennavicat/policy.json          # Auto-discovered upward from the current directory
$OPENNAVICAT_POLICY              # Explicit override (CI, multi-environment)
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

| Field | Effect |
|------|------|
| `defaultTier` | Default tier when the caller does not specify one |
| `maxTier` | Upper bound on tier; the narrower of it and `mcp serve --access` wins |
| `readOnlyDatabases` | Matching databases are read-only; write operations are rejected outright |
| `deniedTables` | Matching tables are always invisible in metadata, queries, and execution plans |
| `requireApproval` | Which risk tiers require human approval (`read` never does) |
| `limits` | Upper bound on returned rows and statement timeout |
| `maskResults` | Columns in result sets suspected to contain personal information are masked by default |
| `approvalTtlSeconds` | Approval validity period; void once it expires |

**Fail closed**: unknown keys, unknown tiers, and invalid version numbers all report `ONV-SEC-002` and refuse to start,
there is no “best-effort parsing” — when the policy is wrong, it must be noticed by a human, not quietly loosened.

```bash
opennavicat policy init            # Generate an annotated template
opennavicat policy validate        # Non-zero exit code on parse failure; suitable for CI
opennavicat policy explain         # Explain the currently effective rules in plain language
opennavicat policy show --json
```

### 8.2 Human Approval (MCP Write Operations)

Dangerous operations are **not** executed just because the caller passed `confirm=true`. The tool signatures contain no such parameter:

1. The model calls `execute_query` with a risk tier falling within `requireApproval` → the server records a
   *pending* approval, returns `error.code = ONV-SEC-003` and `approval.id`; the SQL is not executed.
2. A human reads this SQL in their own terminal and decides:

   ```bash
   opennavicat mcp approvals list            # Pending queue
   opennavicat mcp approvals show apr_1a2b3c # Full statement, risk, reason, expiry
   opennavicat mcp approvals approve apr_1a2b3c --by alice --note "indexes checked"
   opennavicat mcp approvals deny apr_1a2b3c --note "should go through a migration"
   opennavicat mcp approvals watch           # Watches the queue and prints new requests
   ```

3. The model retries with the same statement plus `approval_id`; the server executes it only after validation succeeds.

An approval is bound to four things; any mismatch causes rejection (`ONV-SEC-004`):

| Binding | Description |
|--------|------|
| Connection | Usable only on the connection that created it |
| SQL fingerprint | SHA-256 (ignoring whitespace and trailing semicolons); changing the statement invalidates it |
| Validity period | 15 minutes by default; void once expired |
| Single use | Status becomes `consumed` after consumption; cannot be replayed |

A validation failure does not “burn” the approval (except for expiry), so a wrong connection or statement can be corrected and retried.
State machine: `pending → approved → consumed`, or `pending → denied` / `pending → expired`.
The approval queue is a SQLite file shared by the MCP process and the CLI process, so approval requires no service restart.

### 8.3 Read-Only by Default

- Tools default to tier `read`; `dry_run=true` is allowed at any tier and changes no data.
- `explain_query` only accepts statements classified as `read` — `EXPLAIN ANALYZE` actually executes,
  letting write statements through would amount to bypassing the approval queue, so they are intercepted before being handed to the engine.
- Every statement in `server_diagnostics` is read-only and executed in segments: a segment without permission fails only that segment.

### 8.4 Audit Log

Every tool call (including rejected ones) writes an event to SQLite, with `seq` increasing monotonically and
`prev_hash` chaining a SHA-256 hash chain; modifications or deletions of historical rows will be detected by `audit verify`:

```bash
opennavicat audit list --action execute_query
opennavicat audit show evt_1a2b3c
opennavicat audit verify            # Exit code 0 if the chain is intact; otherwise points out the first broken seq
opennavicat audit export audit.jsonl --format jsonl
```

Recorded fields: who initiated it (`actor`), what was planned (tool name + statement), the policy verdict
(`allowed`/`denied`/`approval-required`/`approved`/`executed`/`dry-run`),
the actual execution result, rows returned or affected, elapsed time, who approved, and the failure error code and reason.

**Redaction**: statements and error details are processed through `redact()` (passwords, tokens, connection strings),
SQL text is truncated to a fixed length, the audit records row counts but not row contents, and exported files contain no result sets.

### 8.5 Reviewable Migrations

`migrate` turns “a change” into files in Git, so what a human reviews is exactly what will ultimately run:

```
.opennavicat/migrations/<id>.sql       # The change itself
.opennavicat/migrations/<id>.json      # Review record: checksum, per-statement risks, targets, history
.opennavicat/migrations/<id>.down.sql  # Optional rollback script
```

| Guarantee | Approach |
|------|------|
| What is reviewed is what is executed | `apply` recomputes the SQL's SHA-256 and compares it with the sidecar; any mismatch is rejected outright |
| Runs only once | `apply` is rejected when the state is already `applied`; a new migration must be written |
| Same policy as MCP | Every statement passes `maxTier` / `readOnlyDatabases` / `deniedTables` before the first statement executes |
| Failures are visible | Executed statement by statement, stopping at the first error; `history` and the audit record how far execution got and which statement failed |
| No false impressions | Atomicity is explicitly **not promised**: some DDL in MySQL / Oracle implicitly commits, so rollback scripts must be written at the `plan` stage |

`migrate apply --dry-run` requires no connection and can be used in CI to verify “whether this migration can run under the current policy”.

## 9. Auditing and Logging

| Log Type | Content | Security Level |
|----------|------|----------|
| Connection logs | Connection time, user, host (no passwords recorded) | INFO |
| Query logs | SQL statements (can be disabled via configuration) | DEBUG |
| Error logs | Error messages (may contain SQL) | WARNING |
| AI logs | Summary of content sent to the LLM | DEBUG |

All logs are output to stderr by default and are not written to disk automatically.

## 10. Supply Chain Security

| Dependency | Version Pinning | Description |
|------|----------|------|
| poetry.lock | ✅ Recommended | Pins all transitive dependency versions |
| pyproject.toml | ✅ Version ranges | Specify the major version, accept patch releases |
| CI/CD dependency scanning | 📋 Planned | Integrate pip-audit or safety |

## 11. Security Checklist

- [ ] Passwords are stored encrypted with Fernet
- [ ] Database connections use SSH/SSL encryption
- [ ] All user input uses parameterized queries
- [ ] AI requests contain no actual data
- [ ] Logs contain no passwords/keys
- [ ] The encryption key is never transmitted over the network
- [ ] Connection resources are released promptly (close on disconnect)
- [ ] The CI/CD pipeline includes dependency security scanning
- [ ] MCP write operations go through human approval, with approvals bound to connection, SQL fingerprint, and validity period
- [ ] The policy file is committed to the repository and validated in CI with `opennavicat policy validate`
- [ ] `opennavicat audit verify` passes on release or inspection
