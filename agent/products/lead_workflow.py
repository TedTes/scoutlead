from __future__ import annotations

from datetime import timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_serializer, model_validator
from sqlalchemy import and_, exists, func, or_, select, true
from sqlalchemy.orm import aliased

from business_attributes.eligibility import DEFAULT_MINIMUM_FACT_CONFIDENCE, eligible_fact_condition
from business_attributes.repository import attribute_value
from db.models import BusinessAttributeModel, BusinessModel, SignalDefinitionModel
from shared.errors import ValidationError
from shared.utils import utcnow


class AttributeRule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    attribute: str = Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=128)
    operator: Literal["present", "equals", "at_least", "at_most"]
    value: bool | float | str | None = None
    providers: list[str] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def validate_operand(self):
        if self.operator == "present" and self.value is not None:
            raise ValueError("A present check does not take a value.")
        if self.operator == "equals" and (
            self.value is None or isinstance(self.value, str) and not self.value.strip()
        ):
            raise ValueError("An equals check needs a value.")
        if self.operator in {"at_least", "at_most"} and type(self.value) is not float:
            raise ValueError("Numeric checks require a number.")
        if any(not provider.strip() or len(provider) > 255 for provider in self.providers):
            raise ValueError("Provider IDs must be non-empty and at most 255 characters.")
        return self

    def condition(self, business_id, *, now, cutoff):
        fact = aliased(BusinessAttributeModel)
        predicates = [
            fact.business_id == business_id,
            fact.attribute_key == self.attribute,
            fact.observed_at >= cutoff,
            eligible_fact_condition(
                fact, minimum_confidence=DEFAULT_MINIMUM_FACT_CONFIDENCE, now=now,
            ),
        ]
        if self.providers:
            predicates.append(fact.source_provider.in_(self.providers))
        if self.operator == "equals":
            if isinstance(self.value, bool):
                predicates.extend((fact.value_type == "boolean", fact.value_boolean.is_(self.value)))
            elif isinstance(self.value, str):
                predicates.extend((
                    fact.value_type == "text",
                    func.lower(func.trim(fact.value_text)) == self.value.strip().lower(),
                ))
            else:
                predicates.extend((fact.value_type == "number", fact.value_number == self.value))
        elif self.operator == "at_least":
            predicates.extend((fact.value_type == "number", fact.value_number >= self.value))
        elif self.operator == "at_most":
            predicates.extend((fact.value_type == "number", fact.value_number <= self.value))
        return exists(select(fact.id).where(*predicates).correlate(BusinessModel))


class AttributeLeadWorkflow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["business_attributes"] = "business_attributes"
    match: Literal["all", "any"] = "all"
    rules: list[AttributeRule] = Field(max_length=12)
    exclude_rules: list[AttributeRule] = Field(default_factory=list, max_length=12)

    @model_serializer(mode="wrap")
    def serialize(self, handler):
        data = handler(self)
        if not self.exclude_rules:
            data.pop("exclude_rules", None)
        return data

    def conditions(self, profile, business_id=BusinessModel.id):
        now = utcnow()
        cutoff = now - timedelta(days=profile.evidence_max_age_days)
        return [rule.condition(business_id, now=now, cutoff=cutoff) for rule in self.rules]

    def condition(self, profile, business_id=BusinessModel.id, *, include_checks=None):
        checks = self.conditions(profile, business_id) if include_checks is None else include_checks
        combine = and_ if self.match == "all" else or_
        now = utcnow()
        cutoff = now - timedelta(days=profile.evidence_max_age_days)
        return and_(
            combine(*checks) if checks else true(),
            *(~rule.condition(business_id, now=now, cutoff=cutoff) for rule in self.exclude_rules),
        )


class LeadMatchEvidence(BaseModel):
    attribute_key: str
    label: str
    operator: str
    expected: bool | float | str | None
    value: bool | float | str
    source: str | None
    source_url: str | None
    observed_at: str
    attribute_id: str


class LeadMatchAttribute(BaseModel):
    key: str
    label: str
    value_type: Literal["boolean", "number", "text"]


def rule_catalog(session):
    return list(session.scalars(
        select(SignalDefinitionModel)
        .where(
            SignalDefinitionModel.status.in_(("active", "derived")),
            SignalDefinitionModel.value_type.in_(("boolean", "number", "text")),
        )
        .order_by(SignalDefinitionModel.label, SignalDefinitionModel.key)
    ))


def validate_workflow(session, config: dict | None) -> None:
    if config is None:
        return
    types = {definition.key: definition.value_type for definition in rule_catalog(session)}
    workflow = AttributeLeadWorkflow.model_validate(config)
    for rule in [*workflow.rules, *workflow.exclude_rules]:
        validate_rule(rule, types)


def validate_rule(rule: AttributeRule, types: dict[str, str]) -> None:
    value_type = types.get(rule.attribute)
    if value_type is None:
        raise ValidationError("Attribute is unavailable for lead matching", {"attribute": rule.attribute})
    if rule.operator != "present" and type(rule.value) is not {
        "boolean": bool, "number": float, "text": str,
    }[value_type]:
        raise ValidationError("Rule value does not match the attribute type", {"attribute": rule.attribute})


def saved_search_workflow(audience):
    return (audience.search_contract or {}).get("attribute_workflow")


def effective_workflow(audience):
    config = saved_search_workflow(audience) or audience.product.lead_workflow
    return AttributeLeadWorkflow.model_validate(config) if config else None


def rule_evidence(rule, fact):
    return {
        "attribute_key": rule.attribute,
        "label": rule.attribute.replace("_", " ").capitalize(),
        "operator": rule.operator,
        "expected": rule.value,
        "value": attribute_value(fact),
        "source": fact.source_provider,
        "source_url": fact.source_url,
        "observed_at": fact.observed_at.isoformat(),
        "attribute_id": fact.id,
    }
