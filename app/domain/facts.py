"""SCW_MILESTONE_FACTS_V1, preserving the published camelCase contract."""

import re
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Text = Annotated[str, Field(strict=True)]
Vnd = Annotated[str, Field(strict=True, pattern=r"^[0-9]+$")]
Percent = Annotated[str, Field(strict=True, pattern=r"^[0-9]+(\.[0-9]{1,2})?$")]
Digest = Annotated[str, Field(strict=True, pattern=r"^[a-f0-9]{64}$")]
NonNegative = Annotated[int, Field(strict=True, ge=0)]


class Fact(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class RuleSetRef(Fact):
    id: Text
    version: Text
    sha256: Digest = ""


class ContractFacts(Fact):
    id: Text
    valueVnd: Vnd
    signedOn: str
    autoReleaseAllowed: bool
    buyerId: Text
    supplierId: Text

    @field_validator("signedOn")
    @classmethod
    def calendar_date(cls, value: str) -> str:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError("ISO calendar date required")
        date.fromisoformat(value)
        return value


class MilestoneFacts(Fact):
    id: Text
    sequence: Annotated[int, Field(strict=True, ge=1)]
    type: Text
    ruleScope: Text
    due: str
    percent: Percent
    plannedVnd: Vnd
    conditionLogic: str
    requiredEvents: list[Text]
    requiredCondition: str
    invoiceRequired: bool
    approvalRequired: bool
    approvalQuorum: NonNegative
    approvalRoles: list[Text]
    holdOnOpenDispute: bool
    latePenalty: bool
    graceDays: NonNegative
    penaltyRatePct: Percent
    maxPenaltyPct: Percent

    @field_validator("due")
    @classmethod
    def calendar_date(cls, value: str) -> str:
        return ContractFacts.calendar_date(value)


class EventFact(Fact):
    id: Text
    contractId: Text
    milestoneId: Text
    occurredAt: str
    type: Text
    status: Text
    actorPartyId: Text
    documentId: Text = ""
    referenceEventId: Text = ""

    @field_validator("occurredAt")
    @classmethod
    def offset_timestamp(cls, value: str) -> str:
        if not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
            r"(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})",
            value,
        ):
            raise ValueError("Timestamp must include an explicit UTC offset")
        parsed = datetime.fromisoformat(value)
        if parsed.utcoffset() is None:
            raise ValueError("Timestamp must include an explicit UTC offset")
        return value


class PartyFact(Fact):
    id: Text
    type: Literal["BUYER", "SUPPLIER", "APPROVER"]
    parentId: Text = ""
    allowedEventTypes: list[Text]
    approvalRole: str
    approvalLimitVnd: Vnd = ""
    canApprovePayment: bool
    status: Text


class EvaluationRequest(Fact):
    schema_name: Literal["SCW_MILESTONE_FACTS_V1"] = Field(alias="schema")
    dryRun: bool = False
    ruleSet: RuleSetRef
    contract: ContractFacts
    milestone: MilestoneFacts
    events: list[EventFact]
    referencedEvents: list[EventFact] = Field(default_factory=list)
    parties: Annotated[list[PartyFact], Field(min_length=2)]
    voidedEventIds: list[Text] = Field(default_factory=list)

    @field_validator("voidedEventIds")
    @classmethod
    def unique_voids(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("Event ids must be unique")
        return value
