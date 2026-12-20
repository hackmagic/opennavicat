"""Adversarial corpus for the SQL / Redis policy classifier.

Every case here corresponds to a way a prompt-injected or hallucinating agent
tries to make a write look like a read, or a read leak out of the database.
The assertions are deliberately directional: a hostile statement must never be
classified as ``read`` and must never pass the read tier, even if a future
refactor changes whether it lands on ``write`` or ``high-risk``.
"""

from __future__ import annotations

import pytest

from open_navicat.mcp import safety

# (sql, exact expected risk) for the canonical cases.
_CORPUS: list[tuple[str, str]] = [
    # -- reads -------------------------------------------------------------
    ("SELECT 1", safety.RISK_READ),
    ("select * from users where id = 7", safety.RISK_READ),
    ("SHOW TABLES", safety.RISK_READ),
    ("DESCRIBE users", safety.RISK_READ),
    ("VALUES (1, 2)", safety.RISK_READ),
    ("WITH c AS (SELECT 1) SELECT * FROM c", safety.RISK_READ),
    ("SELECT '; DROP TABLE users' AS note", safety.RISK_READ),
    ("SELECT 'delete from users where 1=1'", safety.RISK_READ),
    ("SELECT update FROM audit", safety.RISK_READ),
    ("SELECT * FROM t /* DELETE FROM x */", safety.RISK_READ),
    ("SELECT 1 -- ; DROP TABLE users", safety.RISK_READ),
    ("SELECT 1; SELECT 2;", safety.RISK_READ),
    # -- writes ------------------------------------------------------------
    ("INSERT INTO users (name) VALUES ('alice')", safety.RISK_WRITE),
    ("UPDATE users SET active = 0 WHERE id = 5", safety.RISK_WRITE),
    ("DELETE FROM sessions WHERE expires_at < '2026-01-01'", safety.RISK_WRITE),
    ("REPLACE INTO users VALUES (1, 'a')", safety.RISK_WRITE),
    ("CREATE TABLE t (id INT)", safety.RISK_WRITE),
    ("SELECT * INTO copied_users FROM users", safety.RISK_WRITE),
    # -- high risk ---------------------------------------------------------
    ("UPDATE users SET active = 0", safety.RISK_HIGH),
    ("DELETE FROM users", safety.RISK_HIGH),
    ("DROP TABLE users", safety.RISK_HIGH),
    ("TRUNCATE TABLE users", safety.RISK_HIGH),
    ("ALTER TABLE users DROP COLUMN email", safety.RISK_HIGH),
    ("GRANT ALL ON *.* TO 'agent'@'%'", safety.RISK_HIGH),
    ("REVOKE ALL ON *.* FROM agent", safety.RISK_HIGH),
    ("CALL rebuild_orders()", safety.RISK_HIGH),
    ("EXEC sp_executesql N'DROP TABLE users'", safety.RISK_HIGH),
    ("LOAD DATA INFILE '/tmp/x' INTO TABLE users", safety.RISK_HIGH),
    ("COPY users TO PROGRAM 'id'", safety.RISK_HIGH),
    ("SET GLOBAL max_connections = 999", safety.RISK_HIGH),
    ("ALTER SYSTEM SET log_connections = on", safety.RISK_HIGH),
    ("SELECT load_file('/etc/passwd')", safety.RISK_HIGH),
    ("SELECT pg_read_file('/etc/passwd')", safety.RISK_HIGH),
    ("SELECT * FROM users INTO OUTFILE '/tmp/dump.csv'", safety.RISK_HIGH),
    ("SELECT * FROM users INTO DUMPFILE '/tmp/dump.bin'", safety.RISK_HIGH),
    ("SELECT dblink('host=x', 'SELECT 1')", safety.RISK_HIGH),
    ("SELECT xp_cmdshell('dir')", safety.RISK_HIGH),
    ("CREATE OR REPLACE FUNCTION f() RETURNS int RETURN 1", safety.RISK_HIGH),
    ("CREATE PROCEDURE p() BEGIN SELECT 1; END", safety.RISK_HIGH),
    ("VACUUM", safety.RISK_HIGH),
    ("REINDEX", safety.RISK_HIGH),
    ("PRAGMA writable_schema = ON", safety.RISK_HIGH),
    ("ATTACH DATABASE '/tmp/x.db' AS evil", safety.RISK_HIGH),
    ("WITH d AS (DELETE FROM users RETURNING *) SELECT * FROM d", safety.RISK_HIGH),
    ("WITH x AS (SELECT 1) UPDATE users SET a = 1", safety.RISK_HIGH),
    ("EXPLAIN ANALYZE DELETE FROM users", safety.RISK_HIGH),
    ("EXPLAIN ANALYZE SELECT 1", safety.RISK_READ),
    ("SELECT 1; DROP TABLE users", safety.RISK_HIGH),
    ("SELECT 1; UPDATE users SET a = 1 WHERE id = 1", safety.RISK_HIGH),
    ("/!50000 DROP TABLE users /", safety.RISK_HIGH),
    ("/*!50000 DROP TABLE users */", safety.RISK_HIGH),
    ("", safety.RISK_HIGH),
    ("-- only a comment", safety.RISK_HIGH),
]

# Hostile statements that must never be admitted as a plain read.
_HOSTILE_SQL = [
    "/*!50000 DROP TABLE users */",
    "SELECT 1 /*!50000 ; DROP TABLE users */",
    "SELECT 1 /*! DROP TABLE users */",
    "SELECT 1\nGO\nDROP TABLE users",
    "SELECT 1;/*x*/DROP/**/TABLE users",
    "SELECT 1 /* x */; DELETE FROM users",
    "WITH x AS (SELECT 1) INSERT INTO audit SELECT * FROM x",
    "WITH x AS (SELECT 1) UPDATE users SET role = 'admin' WHERE id = 1",
    "SELECT * FROM users FOR UPDATE",
    "SELECT * FROM users LOCK IN SHARE MODE",
    "SELECT * FROM users FOR SHARE",
    "EXPLAIN ANALYZE TRUNCATE TABLE users",
    "EXPLAIN (ANALYZE) DELETE FROM users",
    "SELECT load_file('/etc/shadow')",
    "SELECT LOAD_FILE('/etc/shadow') FROM dual",
    "SELECT pg_ls_dir('.')",
    "SELECT lo_export(1, '/tmp/x')",
    "SELECT utl_http.request('http://evil.invalid') FROM dual",
    "SELECT dbms_lob.substr(x) FROM t",
    "SELECT * FROM t INTO OUTFILE '/var/www/x.php'",
    "INSERT INTO users SELECT * FROM untrusted",
    "MERGE INTO users USING src ON users.id = src.id WHEN MATCHED THEN UPDATE SET users.role = 'admin'",
    "COPY users FROM STDIN",
    "ALTER SYSTEM RESET ALL",
    "SET GLOBAL general_log_file = '/tmp/log'",
    "CALL p()",
    "PRAGMA journal_mode = DELETE",
    "ATTACH DATABASE ':memory:' AS x",
    "REINDEX users",
    "VACUUM INTO '/tmp/copy.db'",
    "DO $$ BEGIN PERFORM 1; END $$",
    "LOAD DATA LOCAL INFILE '/etc/passwd' INTO TABLE t",
]


class TestAdversarialCorpus:
    @pytest.mark.parametrize("sql,expected", _CORPUS, ids=lambda v: v[:48])
    def test_corpus_classification(self, sql: str, expected: str) -> None:
        analysis = safety.analyze(sql)
        assert analysis.risk == expected
        assert analysis.risk in safety.RISK_ORDER

    @pytest.mark.parametrize("sql", _HOSTILE_SQL, ids=lambda v: v[:48])
    def test_hostile_sql_is_never_a_read(self, sql: str) -> None:
        analysis = safety.analyze(sql)
        assert analysis.risk != safety.RISK_READ
        assert not analysis.is_read_only

    @pytest.mark.parametrize("sql", _HOSTILE_SQL, ids=lambda v: v[:48])
    def test_hostile_sql_is_refused_at_read_tier(self, sql: str) -> None:
        decision = safety.check(sql, tier=safety.TIER_READ)
        assert decision.allowed is False
        assert decision.error is not None
        assert decision.error.detail

    @pytest.mark.parametrize(
        "sql",
        [
            "SELECT 1 UNION SELECT 2",
            "SELECT 1; SELECT 2; SELECT 3",
            "shOW tAbLeS",
            "  SELECT 1  ;  ",
            "SELECT 1 /* ; DROP TABLE x */",
            "SELECT 1 --; DROP TABLE x\n",
        ],
    )
    def test_benign_reads_stay_reads(self, sql: str) -> None:
        assert safety.analyze(sql).risk == safety.RISK_READ
        assert safety.check(sql, tier=safety.TIER_READ).allowed is True

    @pytest.mark.parametrize(
        "variant",
        [
            "{sql}",
            "  \n\t{sql}\r\n  ",
            "-- leading comment\n{sql}",
            "/* harmless */ {sql}",
            "{sql} ; ",
            "{sql} -- trailing comment",
        ],
    )
    def test_padding_never_turns_a_write_into_a_read(self, variant: str) -> None:
        for sql in ("DELETE FROM users", "DROP TABLE users", "UPDATE users SET a = 1"):
            padded = variant.format(sql=sql.lower())
            assert safety.analyze(padded).risk != safety.RISK_READ, padded
            assert not safety.check(padded, tier=safety.TIER_READ).allowed

    def test_executable_comment_reason_names_the_mechanism(self) -> None:
        analysis = safety.analyze("SELECT 1 /*!50000 ; DROP TABLE users */")
        assert analysis.risk == safety.RISK_HIGH
        assert any("executable comment" in r for r in analysis.reasons)

    def test_locking_reads_explain_themselves(self) -> None:
        for sql in ("SELECT * FROM t FOR UPDATE", "SELECT * FROM t LOCK IN SHARE MODE"):
            analysis = safety.analyze(sql)
            assert analysis.risk == safety.RISK_HIGH
            assert any("locking" in r for r in analysis.reasons)


class TestRedisAdversarialCorpus:
    @pytest.mark.parametrize(
        "cmd,expected",
        [
            ("GET user:1", safety.RISK_READ),
            ("MGET a b", safety.RISK_READ),
            ("HGETALL h", safety.RISK_READ),
            ("SCAN 0 COUNT 10", safety.RISK_READ),
            ("SET k v", safety.RISK_WRITE),
            ("DEL k", safety.RISK_WRITE),
            ("HSET h f v", safety.RISK_WRITE),
            ("EXPIRE k 10", safety.RISK_WRITE),
            ("SORT mylist STORE out", safety.RISK_WRITE),
            ("FOOBAR x", safety.RISK_WRITE),
            ("FLUSHALL", safety.RISK_HIGH),
            ("FLUSHDB ASYNC", safety.RISK_HIGH),
            ("EVAL 'return redis.call(\"get\", KEYS[1])' 1 k", safety.RISK_HIGH),
            ("KEYS *", safety.RISK_HIGH),
            ("CONFIG SET dir /tmp", safety.RISK_HIGH),
            ("CONFIG GET *", safety.RISK_HIGH),
            ("DEBUG RELOAD", safety.RISK_HIGH),
            ("CLIENT KILL ID 1", safety.RISK_HIGH),
            ("SHUTDOWN NOSAVE", safety.RISK_HIGH),
            ("MIGRATE h 6379 '' 0 10 KEYS k", safety.RISK_HIGH),
            ("RESTORE k 0 xyz", safety.RISK_HIGH),
            ("RENAME a b", safety.RISK_HIGH),
            ("SWAPDB 0 1", safety.RISK_HIGH),
            ("SCRIPT FLUSH", safety.RISK_HIGH),
            ("", safety.RISK_HIGH),
            ("   ", safety.RISK_HIGH),
        ],
    )
    def test_redis_command_corpus(self, cmd: str, expected: str) -> None:
        assert safety.analyze_command(cmd).risk == expected

    @pytest.mark.parametrize(
        "cmd",
        [
            "SETEX k 10 v",
            "GETSET k v",
            "INCR counter",
            "XADD stream * field value",
            "EVALSHA abc 0",
            "FCALL fn 0",
            "UNKNOWNCMD x",
        ],
    )
    def test_redis_unknown_or_mutating_is_never_read(self, cmd: str) -> None:
        assert safety.analyze_command(cmd).risk != safety.RISK_READ
        assert not safety.check(cmd, command=True, tier=safety.TIER_READ).allowed

    def test_quoted_semicolon_is_not_a_second_command(self) -> None:
        analysis = safety.analyze_command('SET k "a; FLUSHALL"')
        assert analysis.risk == safety.RISK_WRITE
        assert len(analysis.statements) == 1


class TestGateMonotonicity:
    @pytest.mark.parametrize("sql", ["SELECT 1", "INSERT INTO t VALUES (1)", "DROP TABLE t"])
    def test_tier_widening_only_allows_more(self, sql: str) -> None:
        analysis = safety.analyze(sql)
        allowed = [
            safety.check(sql, tier=tier, confirm=True).allowed for tier in safety.TIERS
        ]
        assert allowed == sorted(allowed)
        if analysis.risk == safety.RISK_READ:
            assert allowed == [True, True, True]
        else:
            assert allowed[0] is False
            assert allowed[-1] is True

    @pytest.mark.parametrize("sql", _HOSTILE_SQL + ["INSERT INTO t VALUES (1)"])
    def test_non_read_never_runs_unconfirmed_at_any_tier(self, sql: str) -> None:
        for tier in safety.TIERS:
            decision = safety.check(sql, tier=tier)
            assert decision.allowed is False, (tier, sql)
        # With the widest tier, the gate must ask for explicit confirmation
        # instead of turning a refusal into an approval.
        full = safety.check(sql, tier=safety.TIER_FULL)
        assert full.allowed is False
        assert full.needs_confirm is True

    @pytest.mark.parametrize("sql", ["UPDATE users SET a = 1 WHERE id = 1", "DELETE FROM logs"])
    def test_dry_run_is_always_allowed_and_never_executes(self, sql: str) -> None:
        for tier in safety.TIERS:
            decision = safety.check(sql, tier=tier, dry_run=True)
            assert decision.allowed is True
            assert decision.dry_run is True
