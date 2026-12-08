"""Replaceable rule-set store; sample rules are files, never external dataset rows."""

import hashlib
import json
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from .storage import DecisionRepository, json_copy


class RuleSetUnavailable(ValueError):
    def __init__(self, code: str, field: str):
        super().__init__(code)
        self.code = code
        self.field = field


@dataclass(frozen=True)
class RuleScope:
    id: str
    version: str
    sha256: str
    milestone_type: str
    rules: tuple[dict, ...]


class RuleSetStore(Protocol):
    def resolve(
        self, rule_set_id: str, version: str, scope: str, sha256: str = "", milestone_type: str = ""
    ) -> RuleScope: ...


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


class FileRuleSetStore:
    def __init__(self, path: Path | None = None):
        document = json.loads(
            (path or Path(__file__).with_name("rule_sets") / "standard.json").read_text("utf-8")
        )
        self._versions = {}
        for entry in document["ruleSets"]:
            scopes = {}
            for milestone_type in entry["milestoneTypes"]:
                scope = f"{entry['id']}:{milestone_type}"
                scopes[scope] = tuple(
                    {
                        **rule,
                        "rule_id": f"{scope}:{rule['rule_id']}",
                        "release_rule_code": scope,
                        "active": "TRUE",
                    }
                    for rule in document["rules"]
                )
            digest = hashlib.sha256(canonical({**entry, "scopes": scopes})).hexdigest()
            self._versions[entry["id"], entry["version"]] = entry, scopes, digest

    def seed_rows(self) -> list[dict]:
        now = datetime.now(UTC).isoformat()
        return [
            {
                "id": entry["id"],
                "version": entry["version"],
                "status": entry["status"],
                "sha256": digest,
                "scopes": {
                    scope: {"milestoneType": scope.rsplit(":", 1)[1], "rules": rules}
                    for scope, rules in scopes.items()
                },
                "createdAt": now,
                "publishedAt": now,
            }
            for entry, scopes, digest in self._versions.values()
        ]

    def resolve(
        self, rule_set_id: str, version: str, scope: str, sha256: str = "", milestone_type: str = ""
    ) -> RuleScope:
        found = self._versions.get((rule_set_id, version))
        if found is None:
            raise RuleSetUnavailable("RULE_SET_NOT_FOUND", "ruleSet")
        entry, scopes, digest = found
        if entry["status"] != "PUBLISHED":
            raise RuleSetUnavailable("RULE_SET_UNPUBLISHED", "ruleSet")
        if sha256 and sha256 != digest:
            raise RuleSetUnavailable("RULE_SET_HASH_MISMATCH", "ruleSet.sha256")
        selected = select_scope(
            {
                name: {"milestoneType": name.rsplit(":", 1)[1], "rules": rules}
                for name, rules in scopes.items()
            },
            rule_set_id,
            scope,
            milestone_type,
        )
        return RuleScope(
            rule_set_id,
            version,
            digest,
            selected["milestoneType"],
            tuple(dict(rule) for rule in selected["rules"]),
        )


class DatabaseRuleSetStore:
    """Published versions are immutable; cache them after loading from the repository."""

    def __init__(self, repository: DecisionRepository):
        self.repository = repository
        self._lock = threading.Lock()
        self._published: dict[tuple[str, str], dict] = {}

    def preload(self) -> None:
        rows = self.repository.list_rules()
        with self._lock:
            self._published.update(
                {
                    (row["id"], row["version"]): json_copy(row)
                    for row in rows
                    if row["status"] == "PUBLISHED"
                }
            )

    def resolve(
        self, rule_set_id: str, version: str, scope: str, sha256: str = "", milestone_type: str = ""
    ) -> RuleScope:
        key = rule_set_id, version
        with self._lock:
            row = self._published.get(key)
        if row is None:
            row = self.repository.get_rule(*key)
        if row is None:
            raise RuleSetUnavailable("RULE_SET_NOT_FOUND", "ruleSet")
        if row["status"] != "PUBLISHED":
            raise RuleSetUnavailable("RULE_SET_UNPUBLISHED", "ruleSet")
        if sha256 and sha256 != row["sha256"]:
            raise RuleSetUnavailable("RULE_SET_HASH_MISMATCH", "ruleSet.sha256")
        selected = select_scope(row["scopes"], rule_set_id, scope, milestone_type)
        with self._lock:
            self._published.setdefault(key, json_copy(row))
        return RuleScope(
            rule_set_id,
            version,
            row["sha256"],
            selected["milestoneType"],
            tuple(json_copy(selected["rules"])),
        )


def select_scope(scopes: dict, rule_set_id: str, scope: str, milestone_type: str) -> dict:
    """Derive only an unknown type's eight rules shared by every scope in this release."""
    if scope in scopes:
        return scopes[scope]
    if (
        not milestone_type
        or scope != f"{rule_set_id}:{milestone_type}"
        or any(value["milestoneType"] == milestone_type for value in scopes.values())
    ):
        raise RuleSetUnavailable("RULE_SCOPE_NOT_FOUND", "milestone.ruleScope")
    # Strip only scope-dependent identifiers, preserving every business field for comparison.
    common: dict[bytes, dict] | None = None
    for name, value in scopes.items():
        normalized = {}
        for rule in value["rules"]:
            prefix = f"{name}:"
            if not rule["rule_id"].startswith(prefix):
                continue
            candidate = {**rule, "rule_id": rule["rule_id"][len(prefix) :]}
            candidate.pop("release_rule_code", None)
            normalized[canonical(candidate)] = candidate
        common = (
            normalized
            if common is None
            else {
                fingerprint: rule
                for fingerprint, rule in common.items()
                if fingerprint in normalized
            }
        )
    if not common or len(common) != 8:
        raise RuleSetUnavailable("RULE_SCOPE_NOT_FOUND", "milestone.ruleScope")
    return {
        "milestoneType": milestone_type,
        "rules": tuple(
            {**rule, "rule_id": f"{scope}:{rule['rule_id']}", "release_rule_code": scope}
            for rule in sorted(common.values(), key=lambda rule: int(rule["priority"]))
        ),
    }
