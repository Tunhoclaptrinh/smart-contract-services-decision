"""Replaceable rule-set store; sample rules are files, never external dataset rows."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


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
        self, rule_set_id: str, version: str, scope: str, sha256: str = ""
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

    def resolve(self, rule_set_id: str, version: str, scope: str, sha256: str = "") -> RuleScope:
        found = self._versions.get((rule_set_id, version))
        if found is None:
            raise RuleSetUnavailable("RULE_SET_NOT_FOUND", "ruleSet")
        entry, scopes, digest = found
        if entry["status"] != "PUBLISHED":
            raise RuleSetUnavailable("RULE_SET_UNPUBLISHED", "ruleSet")
        if sha256 and sha256 != digest:
            raise RuleSetUnavailable("RULE_SET_HASH_MISMATCH", "ruleSet.sha256")
        if scope not in scopes:
            raise RuleSetUnavailable("RULE_SCOPE_NOT_FOUND", "milestone.ruleScope")
        return RuleScope(
            rule_set_id,
            version,
            digest,
            scope.rsplit(":", 1)[1],
            tuple(dict(rule) for rule in scopes[scope]),
        )
