# 隐私保护

> 更新：2026-12-22

使用 AI 功能时，OpenNavicat 会把数据发送给外部 AI 提供商。本文说明发送哪些数据，以及如何保护敏感信息。

## 发送给 AI 提供商的数据

| 功能 | 发送的数据 | 是否包含真实数据 |
|------|-----------|-----------------|
| `query nl` | Schema：表名/列名、类型 | ❌ 不包含 |
| `ai ask` | Schema 上下文 + 提问内容 | ❌ 不包含 |
| `ai optimize` | SQL + EXPLAIN 计划（行数估算） | 🟡 仅估算值 |
| `ai explain` / `ai fix` | SQL 文本 | ❌ 不包含 |
| `ai agent` | Schema + **查询结果**（最多 10 行，已脱敏） | ✅ **已脱敏** |
| `ai chat` | 对话消息 + Schema 上下文 | ❌ 不包含 |
| `ai data-quality` | Schema 上下文 | ❌ 不包含 |
| `schema design` | 描述文本 | ❌ 不包含 |

## 数据脱敏

`ai agent` 在发送给 LLM 之前自动对敏感数据脱敏：

- **邮箱** → `redacted@example.com`
- **手机号** → `xxxxxxxxxxx`
- **姓名** → `J***n`（保留首尾字符）
- **密码/令牌/密钥** → `****`
- **地址** → `[redacted]`
- **银行卡号** → `4xxxxxxxxxxx`

脱敏在本机完成，数据离开机器之前就已应用。

## 完全离线运行 AI（敏感数据推荐）

用 [Ollama](https://ollama.ai) 在本地运行 LLM——数据不离开本机：

```bash
# 安装 Ollama（一次性）
# https://ollama.ai/download

# 拉取模型
ollama pull llama3

# 配置 OpenNavicat 使用它
opennavicat ai config --provider ollama --api-base http://localhost:11434

# 或使用环境变量
export OPENNAVICAT_AI_PROVIDER=ollama
export OPENNAVICAT_AI_API_BASE=http://localhost:11434
```

## 提供商对比

| 提供商 | 数据是否离开本机 | 是否需要联网 |
|--------|-----------------|-------------|
| **Ollama**（本地） | ❌ 不离开 | ❌ 不需要 |
| **OpenAI** | ✅ 是（发往 api.openai.com） | ✅ 需要 |
| **DeepSeek** | ✅ 是（发往 api.deepseek.com） | ✅ 需要 |
| **自定义** | 取决于所配置的端点 | 视配置而定 |

## 凭据存储

- 数据库与 SSH 密码使用 Fernet（`cryptography` 库）加密后落盘，带 `enc:v1:` 标记；打开数据库时，旧明文行会原地迁移为密文
- 加密密钥是数据库旁一份机器专属文件（`%APPDATA%/OpenNavicat/data/.machine_key`）。它能防止对文件的随意翻看或配置目录被整包复制，**但无法防范已经取得系统账号访问权的人**
- `connections.sqlite` 本身**不加密**，只有密码列是密文；连接配置其余部分（主机、端口、用户、数据库）以明文保存
- AI API Key 保存在 `settings.json`（明文）——建议改用环境变量

## 最佳实践

1. 涉及敏感/生产数据库时**使用 Ollama**
2. API Key **使用环境变量**：`OPENNAVICAT_AI_API_KEY`，而不是 `ai config --api-key`
3. **审核 Agent 生成的 SQL**——`ai agent` 会自动脱敏结果，但生成的语句仍需人工把关
4. 合规场景（HIPAA、SOC2 等）在**隔离环境**中运行

## 环境变量（配置文件的替代方案）

| 变量 | 用途 |
|------|------|
| `OPENNAVICAT_AI_PROVIDER` | AI 提供商 |
| `OPENNAVICAT_AI_API_KEY` | API Key（不写入配置文件） |
| `OPENNAVICAT_AI_API_BASE` | 自定义 API 端点 |
| `OPENNAVICAT_AI_MODEL` | 模型名称 |
