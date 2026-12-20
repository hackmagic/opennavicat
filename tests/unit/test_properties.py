"""Randomized property tests over the parser-heavy utilities.

The project keeps ``hypothesis`` out of the test dependencies, so these tests
use a seeded ``random.Random`` and assert invariants instead of golden values.
A failure prints the seed so it can be reproduced deterministically:

    PROPERTY_SEED=12345 poetry run pytest tests/unit/test_properties.py
"""

from __future__ import annotations

import json
import random
import string
from pathlib import Path

import pytest

from open_navicat.drivers.dsn import dsn_to_connection, info_to_dsn
from open_navicat.errors import PolicyDeniedError
from open_navicat.mcp import safety
from open_navicat.models import ConnectionInfo
from open_navicat.security.policy import Policy, parse_policy
from open_navicat.utils.data_masker import mask_row
from open_navicat.utils.sql_formatter import (
    classify_sql,
    is_cacheable_read,
    requires_confirmation,
    split_statements,
)

_ITERATIONS = 60
_ENGINES = [
    "mysql",
    "postgresql",
    "sqlite",
    "duckdb",
    "sqlserver",
    "clickhouse",
    "oracle",
    "mongodb",
    "redis",
]
_FILE_ENGINES = {"sqlite", "duckdb"}
_SECRET_CHARS = string.ascii_letters + string.digits + " @:/?#%&+=_-.,"


def _rng(seed_offset: int = 0) -> random.Random:
    import os

    raw = os.environ.get("PROPERTY_SEED")
    seed = int(raw) if raw else 20261220
    return random.Random(seed + seed_offset)


def _text(rng: random.Random, alphabet: str, low: int, high: int) -> str:
    return "".join(rng.choice(alphabet) for _ in range(rng.randint(low, high)))


class TestDsnRoundTrip:
    def test_info_to_dsn_to_connection_is_lossless(self) -> None:
        rng = _rng()
        for i in range(_ITERATIONS):
            engine = _ENGINES[i % len(_ENGINES)]
            is_file = engine in _FILE_ENGINES
            charset = rng.choice(["utf8mb4", "utf8", "latin1"])
            pool_min = rng.randint(1, 5)
            info = ConnectionInfo(
                id=f"id-{i}",
                name=f"conn-{i}",
                engine=engine,
                host="" if is_file else _text(rng, string.ascii_lowercase + "-.", 3, 12),
                port=0 if is_file else rng.randint(1024, 65000),
                user="" if is_file else _text(rng, string.ascii_letters + "._-", 1, 10),
                password="" if is_file else _text(rng, _SECRET_CHARS, 1, 16),
                database=(
                    f"/tmp/{_text(rng, string.ascii_lowercase + '_-.', 1, 8)}.db"
                    if is_file
                    else _text(rng, string.ascii_letters + "_-. ", 1, 12)
                ),
                charset=charset,
                use_ssl=rng.choice([True, False]),
                pool_min=pool_min,
                pool_max=pool_min + rng.randint(0, 5),
                connect_timeout=rng.randint(5, 60),
            )
            dsn = info_to_dsn(info, include_password=True)
            back = dsn_to_connection(dsn)
            assert back.engine == engine, dsn
            assert back.database == info.database, dsn
            if is_file:
                assert back.host == ""
                assert back.port == 0
                assert back.user == ""
                assert back.password == ""
                assert info.database in dsn
            else:
                assert back.host == info.host, dsn
                assert back.port == info.port, dsn
                assert back.user == info.user, dsn
                assert back.password == info.password, dsn
                assert back.charset == info.charset, dsn
                assert back.use_ssl is info.use_ssl, dsn
                assert back.pool_min == info.pool_min, dsn
                assert back.pool_max == info.pool_max, dsn
                assert back.connect_timeout == info.connect_timeout, dsn

    def test_password_is_omitted_unless_requested(self) -> None:
        rng = _rng(1)
        for _ in range(_ITERATIONS):
            secret = _text(rng, _SECRET_CHARS, 4, 16)
            info = ConnectionInfo(
                id="",
                name="",
                engine="mysql",
                host="db.local",
                port=3306,
                user="app",
                password=secret,
                database="prod",
            )
            assert secret not in info_to_dsn(info)
            assert secret not in info_to_dsn(info, include_password=True).replace(
                info_to_dsn(info, include_password=True).split("@")[0], ""
            ) or "%" in info_to_dsn(info, include_password=True)
            back = dsn_to_connection(info_to_dsn(info))
            assert back.password == ""


class TestMaskingInvariants:
    _COLUMNS = [
        "id",
        "user_id",
        "email",
        "contact_email",
        "phone",
        "mobile_number",
        "full_name",
        "username",
        "password",
        "api_token",
        "secret_key",
        "home_address",
        "city",
        "created_at",
        "notes",
        "score",
        "credit_card",
        "ssn",
    ]

    def test_mask_never_raises_and_preserves_shape(self) -> None:
        rng = _rng(2)
        values_pool: list[object] = [
            None,
            0,
            1,
            42,
            -7,
            3.14,
            True,
            False,
            {"a": 1},
            [1, 2],
            "\u4f60\u597d\U0001f600",
            "alice@example.com",
            "13800138000",
            "4111 1111 1111 1111",
            "",
            " ",
        ]
        for _ in range(_ITERATIONS):
            columns = [rng.choice(self._COLUMNS) for _ in range(rng.randint(1, 8))]
            row: list[object] = []
            for _col in columns:
                if rng.random() < 0.5:
                    row.append(_text(rng, string.printable, 0, 24))
                else:
                    row.append(rng.choice(values_pool))
            first = mask_row(row, columns)
            second = mask_row(row, columns)
            assert first == second
            assert len(first) == len(row)
            for original, masked in zip(row, first):
                if original is None:
                    assert masked is None
                elif isinstance(original, (dict, list, float, bool)):
                    assert masked is original
            json.dumps(first, ensure_ascii=True, default=str)

    def test_sensitive_columns_do_not_leak_their_value(self) -> None:
        rng = _rng(3)
        for _ in range(_ITERATIONS):
            secret = _text(rng, string.ascii_letters + string.digits, 6, 20)
            # Raw values for the column families the heuristics recognise.
            cases: list[tuple[str, object, str | None, bool]] = [
                ("password", secret, "****", False),
                ("api_token", secret, "****", False),
                ("secret_key", secret, "****", False),
                ("email", f"{secret}@corp.example", "redacted@example.com", False),
                ("phone", rng.randint(1000000000, 9999999999), None, False),
                ("ssn", rng.randint(100000000, 999999999), None, True),
                ("credit_card", rng.randint(10**15, 10**16 - 1), None, True),
                ("home_address", f"{secret} street", "[redacted]", False),
            ]
            column, value, expected, keeps_first = rng.choice(cases)
            result = mask_row([value], [column])[0]
            assert secret not in str(result)
            if isinstance(value, int):
                assert isinstance(result, str)
                assert len(result) == len(str(value))
                assert set(result[1:]) <= {"x"}
                if keeps_first:
                    assert result[0] == str(value)[0]
                else:
                    assert set(result) <= {"x"}
            if expected is not None:
                assert result == expected, (column, value)

    def test_normal_columns_pass_through(self) -> None:
        rng = _rng(4)
        plain = _text(rng, string.ascii_letters + " 123", 1, 20)
        for column in ("id", "user_id", "created_at", "score", "notes", "title"):
            assert mask_row([plain], [column]) == [plain]
            assert mask_row([123], [column]) == [123]


class TestPolicyProperties:
    @staticmethod
    def _policy(rng: random.Random) -> Policy:
        tiers = list(safety.TIERS)
        risks = [safety.RISK_WRITE, safety.RISK_HIGH]
        read_only = tuple(
            sorted(
                {
                    f"{_text(rng, string.ascii_lowercase + '_*', 2, 6)}"
                    for _ in range(rng.randint(0, 3))
                }
            )
        )
        denied = tuple(
            sorted(
                {
                    rng.choice(
                        [
                            "secrets",
                            "*.passwords",
                            f"{_text(rng, string.ascii_lowercase, 2, 5)}.users",
                        ]
                    )
                    for _ in range(rng.randint(0, 3))
                }
            )
        )
        return Policy(
            default_tier=rng.choice(tiers),
            max_tier=rng.choice(tiers),
            read_only_databases=read_only,
            denied_tables=denied,
            require_approval=tuple(r for r in risks if rng.random() < 0.5),
            row_limit=rng.randint(1, 10_000),
            timeout_s=float(rng.randint(1, 300)),
            mask_results=rng.choice([True, False]),
            approval_ttl_s=float(rng.randint(30, 86_400)),
            source=_text(rng, string.ascii_lowercase + "/_-", 3, 12),
        )

    def test_to_dict_parse_policy_roundtrip(self) -> None:
        rng = _rng(5)
        for _ in range(_ITERATIONS):
            original = self._policy(rng)
            payload = original.to_dict()
            json.dumps(payload)  # must stay JSON friendly
            restored = parse_policy(json.loads(json.dumps(payload)), source=original.source)
            assert restored == original

    def test_glob_matching_is_case_insensitive_and_exact_to_fnmatch(self) -> None:
        import fnmatch

        rng = _rng(6)
        for _ in range(_ITERATIONS):
            token = _text(rng, string.ascii_letters, 1, 6)
            suffix = _text(rng, string.ascii_lowercase, 0, 4)
            pattern = rng.choice(
                [
                    f"{token.upper()}*",
                    f"*{token.lower()}",
                    f"{token[:1]}?{token[1:]}",
                    f"{token.lower()}_{suffix}",
                ]
            )
            policy = Policy(read_only_databases=(pattern,), denied_tables=(pattern,))
            candidate = _text(rng, string.ascii_lowercase, 1, 8)
            expected = fnmatch.fnmatchcase(candidate.lower(), pattern.lower())
            assert policy.database_is_read_only(candidate) is expected
            assert policy.database_is_read_only(candidate.upper()) is expected
            assert policy.table_is_denied("app", candidate) is expected
            if expected:
                state = "  ".join(candidate.split())
                assert policy.database_is_read_only(state)

    def test_read_only_database_refuses_only_writes(self) -> None:
        rng = _rng(7)
        for _ in range(_ITERATIONS):
            name = _text(rng, string.ascii_lowercase, 3, 8)
            policy = Policy(read_only_databases=(f"{name[:2]}*",))
            assert policy.database_is_read_only(name) is True
            policy.check_database(name, writing=False)
            with pytest.raises(PolicyDeniedError):
                policy.check_database(name, writing=True)
            other = "zzzzzz"
            policy.check_database(other, writing=True)

    def test_approval_required_matches_policy(self) -> None:
        rng = _rng(8)
        for _ in range(_ITERATIONS):
            policy = self._policy(rng)
            for risk in (safety.RISK_READ, safety.RISK_WRITE, safety.RISK_HIGH):
                assert policy.approval_required(risk) is (
                    risk in policy.require_approval and risk != safety.RISK_READ
                )


class TestSqlSplitterProperties:
    _VERBS = [
        ("SELECT 1", "read"),
        ("INSERT INTO logs (msg) VALUES ('x')", "write"),
        ("UPDATE users SET active = 0 WHERE id = 1", "write"),
        ("DELETE FROM sessions WHERE id = 2", "write"),
        ("DROP TABLE old_users", "high-risk"),
    ]

    @staticmethod
    def _spacing(rng: random.Random) -> str:
        return rng.choice([" ", "  ", "\n", "\n\t", "\r\n"])

    def test_generated_read_scripts_stay_read(self) -> None:
        rng = _rng(9)
        for _ in range(_ITERATIONS):
            count = rng.randint(1, 6)
            parts: list[str] = []
            for i in range(count):
                keyword = rng.choice(["SELECT", "select", "Select"])
                sep = self._spacing(rng)
                parts.append(f"{keyword}{sep}{i + 1}")
            script = rng.choice([";", ";\n", " ; ", ";\r\n"]).join(parts)
            if rng.random() < 0.5:
                script += ";"
            assert len(split_statements(script)) == count
            assert classify_sql(script) == "select"
            assert requires_confirmation(script) is False
            assert is_cacheable_read(script) is True
            assert safety.analyze(script).risk == safety.RISK_READ

    def test_injected_write_is_never_missed(self) -> None:
        rng = _rng(10)
        for _ in range(_ITERATIONS):
            reads = [f"SELECT {i}" for i in range(rng.randint(0, 4))]
            dangerous, expected = rng.choice(self._VERBS[1:])
            position = rng.randint(0, len(reads))
            statements = [*reads]
            statements.insert(position, dangerous)
            joiner = rng.choice(["; ", ";\n", ";  \t"])
            script = joiner.join(statements)
            if rng.random() < 0.5:
                script = f"  {script}  ;  "
            assert classify_sql(script) != "select"
            assert requires_confirmation(script) is True
            assert is_cacheable_read(script) is False
            analysis = safety.analyze(script)
            assert analysis.risk != safety.RISK_READ
            assert not safety.check(script, tier=safety.TIER_READ).allowed
            risk = analysis.risk
            assert risk in safety.RISK_ORDER
            if risk == safety.RISK_HIGH or len(statements) > 1:
                assert risk == safety.RISK_HIGH

    def test_semicolons_inside_literals_do_not_split(self) -> None:
        rng = _rng(11)
        for _ in range(_ITERATIONS):
            payload = "".join(rng.choice(string.ascii_letters + "; ") for _ in range(12))
            payload = payload.replace("'", "")
            script = f"SELECT '{payload}' AS v; SELECT 2"
            assert len(split_statements(script)) == 2
            assert classify_sql(script) == "select"
            assert safety.analyze(script).risk == safety.RISK_READ
