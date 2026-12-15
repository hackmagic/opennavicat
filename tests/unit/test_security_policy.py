"""Tests for the policy document (open_navicat.security.policy)."""

from __future__ import annotations

import json

import pytest

from open_navicat.errors import PolicyConfigError, PolicyDeniedError
from open_navicat.security import policy as p


class TestDefaults:
    def test_builtin_defaults_are_read_only_with_approvals(self) -> None:
        doc = p.Policy()
        assert doc.default_tier == "read"
        assert doc.max_tier == "full"
        assert doc.require_approval == ("write", "high-risk")
        assert doc.row_limit == 100
        assert doc.mask_results is True

    def test_to_dict_is_json_friendly(self) -> None:
        payload = p.Policy().to_dict()
        assert payload["defaultTier"] == "read"
        assert payload["limits"] == {"rowLimit": 100, "timeoutSeconds": 30.0}
        json.dumps(payload)


class TestParsing:
    def test_camel_case_document(self) -> None:
        doc = p.parse_policy(
            {
                "version": 1,
                "defaultTier": "read",
                "maxTier": "safe-write",
                "readOnlyDatabases": ["prod*"],
                "deniedTables": ["*.secrets"],
                "requireApproval": ["high-risk"],
                "limits": {"rowLimit": 10, "timeoutSeconds": 5},
                "maskResults": False,
                "approvalTtlSeconds": 60,
            },
            source="test",
        )
        assert doc.max_tier == "safe-write"
        assert doc.read_only_databases == ("prod*",)
        assert doc.denied_tables == ("*.secrets",)
        assert doc.require_approval == ("high-risk",)
        assert doc.row_limit == 10
        assert doc.timeout_s == 5.0
        assert doc.mask_results is False
        assert doc.approval_ttl_s == 60.0
        assert doc.source == "test"

    def test_snake_case_aliases(self) -> None:
        doc = p.parse_policy(
            {
                "default_tier": "safe-write",
                "max_tier": "safe-write",
                "denied_tables": ["audit_log"],
                "row_limit": 7,
                "timeout_seconds": 2.5,
            }
        )
        assert doc.default_tier == "safe-write"
        assert doc.denied_tables == ("audit_log",)
        assert doc.row_limit == 7
        assert doc.timeout_s == 2.5

    def test_comment_keys_are_ignored(self) -> None:
        doc = p.parse_policy({"_comment": "why", "maxTier": "read"})
        assert doc.max_tier == "read"

    def test_a_single_pattern_is_accepted_as_a_list(self) -> None:
        assert p.parse_policy({"deniedTables": "users"}).denied_tables == ("users",)

    def test_unknown_key_is_rejected(self) -> None:
        with pytest.raises(PolicyConfigError) as exc:
            p.parse_policy({"deniedTable": ["users"]})
        assert exc.value.code == "ONV-SEC-002"
        assert "deniedTable" in exc.value.detail

    def test_unknown_tier_is_rejected_not_widened(self) -> None:
        with pytest.raises(PolicyConfigError):
            p.parse_policy({"maxTier": "everything"})

    def test_wrong_version_is_rejected(self) -> None:
        with pytest.raises(PolicyConfigError) as exc:
            p.parse_policy({"version": 99})
        assert "version" in exc.value.detail

    def test_non_object_document_is_rejected(self) -> None:
        with pytest.raises(PolicyConfigError):
            p.parse_policy([])  # type: ignore[arg-type]

    def test_bad_limit_is_rejected(self) -> None:
        with pytest.raises(PolicyConfigError):
            p.parse_policy({"limits": {"rowLimit": 0}})

    def test_bad_risk_is_rejected(self) -> None:
        with pytest.raises(PolicyConfigError):
            p.parse_policy({"requireApproval": ["danger"]})

    def test_mask_must_be_boolean(self) -> None:
        with pytest.raises(PolicyConfigError):
            p.parse_policy({"maskResults": "yes"})


class TestMatching:
    def test_read_only_database_patterns(self) -> None:
        doc = p.Policy(read_only_databases=("prod*", "billing"))
        assert doc.database_is_read_only("production")
        assert doc.database_is_read_only("BILLING")
        assert not doc.database_is_read_only("staging")

    def test_denied_table_matches_bare_and_qualified_names(self) -> None:
        doc = p.Policy(denied_tables=("secrets", "app.audit_*"))
        assert doc.table_is_denied("app", "secrets")
        assert doc.table_is_denied("other", "app.secrets")
        assert doc.table_is_denied("app", "audit_log")
        assert not doc.table_is_denied("app", "users")

    def test_check_tables_names_what_was_denied(self) -> None:
        doc = p.Policy(denied_tables=("users",))
        with pytest.raises(PolicyDeniedError) as exc:
            doc.check_tables("app", ["orders", "users"])
        assert "users" in exc.value.detail
        assert "orders" not in exc.value.detail

    def test_read_only_database_only_blocks_writes(self) -> None:
        doc = p.Policy(read_only_databases=("prod",))
        doc.check_database("prod", writing=False)
        with pytest.raises(PolicyDeniedError):
            doc.check_database("prod", writing=True)

    def test_approval_required_never_covers_a_read(self) -> None:
        doc = p.Policy(require_approval=("read", "write"))
        assert doc.approval_required("read") is False
        assert doc.approval_required("write") is True


class TestTiers:
    def test_effective_tier_is_the_narrowest_of_all_ceilings(self) -> None:
        doc = p.Policy(max_tier="safe-write")
        assert doc.effective_tier("full") == "safe-write"
        assert doc.effective_tier("full", "read") == "read"
        assert doc.effective_tier("read", "full") == "read"

    def test_default_tier_applies_when_nothing_was_requested(self) -> None:
        assert p.Policy(default_tier="safe-write").effective_tier("") == "safe-write"


class TestDiscovery:
    def test_workspace_policy_is_found_from_a_child_directory(self, tmp_path) -> None:
        nested = tmp_path / "a" / "b"
        nested.mkdir(parents=True)
        target = tmp_path / p.WORKSPACE_DIR / p.POLICY_FILENAME
        target.parent.mkdir()
        target.write_text("{}", encoding="utf-8")
        assert p.find_policy(start=nested, env={}) == target

    def test_environment_override_wins(self, tmp_path) -> None:
        explicit = tmp_path / "custom.json"
        assert p.find_policy(env={p.POLICY_ENV: str(explicit)}) == explicit

    def test_no_policy_returns_none(self, tmp_path) -> None:
        assert p.find_policy(start=tmp_path, env={}) is None

    def test_an_explicit_missing_file_is_an_error(self, tmp_path) -> None:
        with pytest.raises(PolicyConfigError):
            p.load_policy(tmp_path / "nope.json")

    def test_load_reads_a_workspace_document(self, tmp_path) -> None:
        target = tmp_path / p.WORKSPACE_DIR / p.POLICY_FILENAME
        target.parent.mkdir()
        target.write_text('{"maxTier": "read"}', encoding="utf-8")
        doc = p.load_policy(start=tmp_path, env={})
        assert doc.max_tier == "read"
        assert doc.source == str(target)

    def test_broken_json_is_reported_with_the_path(self, tmp_path) -> None:
        target = tmp_path / "policy.json"
        target.write_text("{", encoding="utf-8")
        with pytest.raises(PolicyConfigError) as exc:
            p.read_policy(target)
        assert "not valid JSON" in exc.value.detail


class TestTemplate:
    def test_template_round_trips(self, tmp_path) -> None:
        target = p.write_template(tmp_path / "policy.json")
        doc = p.load_policy(target)
        assert doc.default_tier == "read"
        assert doc.require_approval == ("write", "high-risk")

    def test_template_refuses_to_clobber(self, tmp_path) -> None:
        target = tmp_path / "policy.json"
        target.write_text("{}", encoding="utf-8")
        with pytest.raises(PolicyConfigError):
            p.write_template(target)
        p.write_template(target, force=True)

    def test_describe_mentions_every_rule(self) -> None:
        doc = p.Policy(read_only_databases=("prod",), denied_tables=("secrets",))
        text = "\n".join(doc.describe())
        assert "prod" in text
        assert "secrets" in text
        assert "approval" in text
