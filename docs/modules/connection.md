# Connection Management Module Detailed Design

> Module: connection_manager / connection_dialog / local_config / ssh_tunnel

## 1. Functional Description

Manages the lifecycle of all database connections: create, edit, test, save, open, close. Supports SSH tunnels and SSL encryption. Supports five engines: MySQL, PostgreSQL, SQLite, MongoDB, and Redis.

## 2. Architecture

```
┌──────────────────────────────────────────────────────────────┐
│  CLI: conn_cmd.py         GUI: ConnectionDialog             │
│  list/add/edit/remove/test/open                              │
└──────────────────────┬───────────────────────────────────────┘
                       │
┌──────────────────────▼───────────────────────────────────────┐
│  ConnectionManager (services/connection_manager.py)          │
│  connect() / disconnect() / list_saved() / delete_saved()    │
└──────────┬──────────────────────────────┬────────────────────┘
           │                              │
┌──────────▼──────┐            ┌──────────▼──────┐
│  ConnectionPool  │            │  LocalConfigDB  │
│  (dal/)          │            │  (dal/)          │
│  in-memory cache  │            │  SQLite storage   │
│  open/close/get  │            │  save/list/del   │
└──────┬───────────┘            └──────────────────┘
       │
┌──────▼──────────────────────────────────────┐
│  MySQLConnector (aiomysql)                  │
│  PostgreSQLConnector (asyncpg)              │
│  MongoConnector (motor)                     │
│  RedisConnector (redis.asyncio)             │
│  SQLiteConnector (aiosqlite)                │
│  DuckDBConnector (duckdb)                   │
│  → SSH Tunnel (asyncssh)                    │
└─────────────────────────────────────────────┘
```

## 3. Class Design

### ConnectionInfo (models/connection.py)

```python
@dataclass
class ConnectionInfo:
    id: str          # UUID hex(12)
    name: str        # user-defined name
    engine: str      # database engine: mysql|postgresql|sqlite|mongodb|redis
    host: str        # database host
    port: int        # port (default 3306)
    user: str        # username
    password: str    # password (plaintext in memory, encrypted at rest)
    database: str    # default database (optional)
    charset: str     # charset (utf8mb4)
    use_ssh: bool    # SSH tunnel switch
    ssh_host/port/user/password/key_file
    use_ssl: bool    # SSL switch
    ssl_ca/cert/key
    pool_min/max     # connection pool size
    connect_timeout  # timeout in seconds
```

### ConnectionDialog (ui/dialogs/connection_dialog.py)

Three-tab dialog:
- **General**: host/port/user/password/database/charset
- **SSH**: tunnel configuration (fields enabled after checking)
- **SSL**: certificate configuration (fields enabled after checking)

Buttons: [Test Connection] [OK] [Cancel]

### ConnectionManager (services/connection_manager.py)

```
connect(info)       → ConnectionPool.open(info)
                        └─ SSH? → SSHTunnel → MySQLConnector
                      → LocalConfigDB.save_connection(info)
disconnect(id)      → ConnectionPool.close(id)
                        └─ MySQLConnector.disconnect()
                        └─ SSHTunnel.close() (if exists)
list_saved()        → LocalConfigDB.list_connections()
get_saved(id)       → LocalConfigDB.get_connection(id)
delete_saved(id)    → ConnectionPool.close(id)
                      → LocalConfigDB.delete_connection(id)
```

### LocalConfigDB (dal/local_config.py)

SQLite table structure:

```sql
CREATE TABLE connections (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    host TEXT NOT NULL DEFAULT '127.0.0.1',
    port INTEGER NOT NULL DEFAULT 3306,
    user TEXT NOT NULL DEFAULT 'root',
    password TEXT DEFAULT '',          -- Fernet ciphertext, prefix enc:v1:
    database TEXT DEFAULT '',
    charset TEXT DEFAULT 'utf8mb4',
    use_ssh INTEGER DEFAULT 0,
    ssh_host TEXT DEFAULT '',
    ssh_port INTEGER DEFAULT 22,
    ssh_user TEXT DEFAULT '',
    ssh_password TEXT DEFAULT '',      -- Fernet ciphertext, prefix enc:v1:
    ssh_key_file TEXT DEFAULT '',
    use_ssl INTEGER DEFAULT 0,
    ssl_ca TEXT DEFAULT '',
    ssl_cert TEXT DEFAULT '',
    ssl_key TEXT DEFAULT '',
    color TEXT DEFAULT '#4A90D9',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE settings (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE snippets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    sql_text TEXT NOT NULL,
    description TEXT DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
```

## 4. SSH Tunnel Flow

```
1. SSHTunnel.connect()
   - paramiko.SSHClient()
   - set AutoAddPolicy (or StrictHostKeyChecking)
   - connect(ssh_host, ssh_port, ssh_user, password/pkey)
   - Transport.request_port_forward("", local_port, db_host, db_port)

2. MySQLConnector connection
   - change host = "127.0.0.1"
   - change port = local_port
   - connect() → reach the target through the SSH tunnel

3. Close
   - first MySQLConnector.disconnect()
   - then SSHTunnel.close()
```

## 5. Password Security

```
Plaintext password
    ↓
cryptography.Fernet (AES-128-GCM)
    ↓
PBKDF2HMAC (SHA-256, 100000 iterations)
    ↓
Machine identifier (COMPUTERNAME)
    ↓
Encrypted ciphertext → SQLite
```

- Encryption is done in memory
- The key never travels over the network
- Original passwords cannot be decrypted after changing machines

## 6. CLI Command Examples

```bash
# Add a connection and test it
opennavicat conn add --name "Prod" --host prod.example.com --user admin --test

# Add via SSH
opennavicat conn add --name "Staging" --host db.internal \
  --ssh-host bastion.example.com --ssh-user jump \
  --test

# Add a MongoDB connection
opennavicat conn add --name "Analytics" --engine mongodb --host mongo.example.com --port 27017

# Add a Redis connection
opennavicat conn add --name "Cache" --engine redis --host redis.example.com --port 6379

# Activate a connection
opennavicat conn open "Prod"

# Remove
opennavicat conn remove "Old Server" --force
```

## 7. Connection Storage Location

| Platform | Path |
|------|------|
| Windows | `%APPDATA%\OpenNavicat\data\connections.sqlite` |
| macOS | `~/Library/Application Support/OpenNavicat/data/connections.sqlite` |
| Linux | `~/.config/OpenNavicat/data/connections.sqlite` |

## 8. Future Extensions

- **Connection grouping**: organize connections with folders/color tags
- **Connection search**: search by name/host
- **Connection import/export**: exchange connection configurations in JSON format
- **Connection sharing**: share via URI after encryption
- **Cloud database discovery**: automatically scan cloud platform database instances
