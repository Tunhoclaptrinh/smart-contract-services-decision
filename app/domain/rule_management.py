"""Validated versioned rule definitions and the existing engine safety gate."""

import hashlib
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.errors import Problem
from engine import expressions, safety

from .rule_sets import canonical

Identifier = Annotated[str, Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9_.:-]+$")]
Expression = Annotated[str, Field(min_length=1, max_length=2048)]


class RuleInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    ruleId: Identifier
    priority: Annotated[int, Field(ge=1, le=1000000)]
    conditionExpression: Expression
    decision: Literal["RELEASE", "HOLD", "PENALTY", "REJECT"]
    reasonCode: Identifier
    penaltyAmountFormula: Expression
    payableAmountFormula: Expression


class ScopeInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    milestoneType: Identifier
    rules: Annotated[list[RuleInput], Field(min_length=1, max_length=100)]


class RuleSetInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: Identifier
    version: Identifier
    scopes: Annotated[dict[Identifier, ScopeInput], Field(min_length=1, max_length=32)]

    def draft(self) -> dict:
        scopes = {}
        for scope_id, scope in self.scopes.items():
            rows = []
            for rule in sorted(scope.rules, key=lambda row: row.priority):
                rows.append(
                    {
                        "rule_id": rule.ruleId,
                        "priority": str(rule.priority),
                        "condition_expression": rule.conditionExpression,
                        "decision": rule.decision,
                        "reason_code": rule.reasonCode,
                        "penalty_amount_formula": rule.penaltyAmountFormula,
                        "payable_amount_formula": rule.payableAmountFormula,
                        "release_rule_code": scope_id,
                        "active": "TRUE",
                    }
                )
            scopes[scope_id] = {"milestoneType": scope.milestoneType, "rules": rows}
        validate_scopes(scopes, publishing=False)
        payload = {"id": self.id, "version": self.version, "scopes": scopes}
        return {
            **payload,
            "status": "DRAFT",
            "sha256": hashlib.sha256(canonical(payload)).hexdigest(),
            "createdAt": datetime.now(UTC).isoformat(),
            "publishedAt": None,
        }


class PublishInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    version: Identifier


def validate_scopes(scopes: dict, *, publishing: bool) -> None:
    errors = []
    rows = []
    for scope_id, scope in scopes.items():
        priorities, identifiers = set(), set()
        for index, rule in enumerate(scope["rules"]):
            field = f"scopes.{scope_id}.rules.{index}"
            if rule["priority"] in priorities or rule["rule_id"] in identifiers:
                errors.append({"field": field, "code": "DUPLICATE_RULE"})
            priorities.add(rule["priority"])
            identifiers.add(rule["rule_id"])
            for name, api_name in (
                ("condition_expression", "conditionExpression"),
                ("penalty_amount_formula", "penaltyAmountFormula"),
                ("payable_amount_formula", "payableAmountFormula"),
            ):
                try:
                    expressions.compile_rule(rule[name], exact=True)
                except (ValueError, SyntaxError, RecursionError) as exc:
                    errors.append(
                        {
                            "field": f"{field}.{api_name}",
                            "code": getattr(exc, "code", "SYNTAX_ERROR"),
                        }
                    )
            rows.append(rule)
    if not errors:
        try:
            report = safety.check_rules(rows)
            errors.extend(
                {"field": f"scopes.{item['scope']}.rules", "code": item["code"]}
                for item in report["violations"]
            )
        except (ArithmeticError, ValueError, TypeError, KeyError, OverflowError) as exc:
            errors.append({"field": "scopes", "code": getattr(exc, "code", "EVALUATION_ERROR")})
    if errors:
        raise Problem(
            409 if publishing else 422,
            "RULE_VERSION_UNSAFE" if publishing else "RULE_SET_INVALID",
            errors=errors,
        )
