"""Compose safe multiline answers from already approved atomic facts.

The recipes contain only layout and labels. Every inserted business value still
comes from a context-resolved ``KnowledgeCandidate`` produced from the canonical
knowledge JSON.
"""

from collections.abc import Callable, Sequence

from models.knowledge import IntentSemantics, KnowledgeCandidate

AFFIRMATIVE_VALUES = {"yes", "true", "ja"}


def _derived_candidate(
        candidate_id: str,
        label: str,
        questions: dict[str, list[str]],
        component_ids: Sequence[str],
        candidates_by_id: dict[str, KnowledgeCandidate],
        render: Callable[[list[str]], str],
) -> KnowledgeCandidate | None:
    """Build one candidate only when every approved component is available."""
    components = [candidates_by_id.get(item) for item in component_ids]
    if any(component is None for component in components):
        return None

    resolved_components = [
        component
        for component in components
        if component is not None
    ]
    return KnowledgeCandidate(
        id=candidate_id,
        intent_id=candidate_id,
        label=label,
        category="compound_answer",
        questions=questions,
        response_type="text",
        semantics=IntentSemantics(topic="compound_answer", answer_kind="text"),
        fact_id=f"runtime.composed.{candidate_id}",
        component_fact_ids=[
            fact_id for component in resolved_components
            for fact_id in (component.component_fact_ids or [component.fact_id])
        ],
        value=render([component.value for component in resolved_components]),
    )


def _address_block(values: list[str]) -> str:
    """Format company identity, address, and communication details by line."""
    name, street, postal_code, city, country, phone, fax, website = values
    return "\n".join(
        [
            name,
            street,
            f"{postal_code} {city}",
            country,
            f"Phone : {phone}",
            f"Fax : {fax}",
            f"Website: {website}",
        ]
    )


def _contact_block(values: list[str]) -> str:
    """Format one department's approved name, email, and phone by line."""
    return "\n".join(values)


def _comma_separated(values: list[str]) -> str:
    """Place two approved sign-off values together on one labelled line."""
    return ", ".join(values)


def _signer_function_and_name(values: list[str]) -> str:
    """Keep a signer's full name together when Word wraps a narrow cell."""
    function, name = values
    nonbreaking_name = name.replace(" ", "\u00a0")
    return f"{function}\n{nonbreaking_name}"


def _gfsi_summary_candidates(
        candidates_by_id: dict[str, KnowledgeCandidate],
) -> list[KnowledgeCandidate]:
    """Compose current GFSI standards and issuers from atomic approved facts."""
    standards = (
        (
            "BRC",
            "certification.brc.manufacturer_active",
            "certification.brc.issuer",
        ),
        (
            "IFS Food",
            "certification.ifs.manufacturer_active",
            "certification.ifs.issuer",
        ),
    )
    active_standards = [
        (name, active, candidates_by_id.get(issuer_id))
        for name, active_id, issuer_id in standards
        if (
            (active := candidates_by_id.get(active_id)) is not None
            and active.value.strip().casefold() in AFFIRMATIVE_VALUES
        )
    ]
    if not active_standards:
        return []

    result = [
        KnowledgeCandidate(
            id="certification.gfsi.standards_summary",
            intent_id="certification.gfsi.standards_summary",
            label="Current GFSI standards",
            category="certifications",
            questions={
                "en": [
                    "According to which GFSI standard are you certified?",
                    "Which current GFSI standards do you hold?",
                    "Please specify the GFSI certification in place",
                ],
            },
            response_type="text",
            semantics=IntentSemantics(topic="certifications", answer_kind="list"),
            topic_aliases=["certification", "certificates", "GFSI", "BRC", "IFS"],
            fact_id="runtime.composed.certification.gfsi.standards_summary",
            component_fact_ids=[active.fact_id for _, active, _ in active_standards],
            value=", ".join(name for name, _, _ in active_standards),
        )
    ]

    # A partial issuer list could incorrectly imply that one approved standard
    # has no issuer. Leave the combined answer unavailable unless all are known.
    if all(issuer is not None for _, _, issuer in active_standards):
        result.append(
            KnowledgeCandidate(
                id="certification.gfsi.issuers_summary",
                intent_id="certification.gfsi.issuers_summary",
                label="Issuers of current GFSI certificates",
                category="certifications",
                questions={
                    "en": [
                        "Who issued the GFSI certificates?",
                        "Certificate issued by",
                    ],
                },
                response_type="text",
                semantics=IntentSemantics(topic="certifications", answer_kind="name"),
                topic_aliases=["certification", "certificates", "GFSI", "BRC", "IFS"],
                fact_id="runtime.composed.certification.gfsi.issuers_summary",
                component_fact_ids=list(dict.fromkeys(
                    fact_id for _, active, issuer in active_standards
                    if issuer is not None
                    for fact_id in (active.fact_id, issuer.fact_id)
                )),
                value=" / ".join(
                    issuer.value
                    for _, _, issuer in active_standards
                    if issuer is not None
                ),
            )
        )
    return result


def compose_knowledge_candidates(
        candidates: Sequence[KnowledgeCandidate],
) -> list[KnowledgeCandidate]:
    """Append reusable compound candidates without duplicating answer data."""
    result = list(candidates)
    candidates_by_id = {candidate.id: candidate for candidate in result}

    address_candidate = _derived_candidate(
        candidate_id="organization.address.contact_block",
        label="Full company address and communication details",
        questions={
            "en": [
                "Company address: name, street, postal code, city, country, "
                "phone, fax and web page",
                "Full address and contact details",
            ],
            "pl": ["Adres firmy: nazwa, ulica, kod, miejscowość i dane kontaktowe"],
        },
        component_ids=(
            "organization.legal_name",
            "organization.address.street",
            "organization.address.postal_code",
            "organization.address.city",
            "organization.address.country",
            "organization.phone",
            "organization.fax",
            "organization.website",
        ),
        candidates_by_id=candidates_by_id,
        render=_address_block,
    )
    if address_candidate is not None:
        result.append(address_candidate)

    contact_roles = {
        "sales": "Sales contact details",
        "quality": "Quality contact details",
        "emergency": "Emergency contact details",
        "emergency.after_hours": "Out-of-hours emergency contact details",
    }
    for candidate in candidates_by_id.values():
        if candidate.id.startswith("contact.") and candidate.id.endswith(".name"):
            role = candidate.id.removeprefix("contact.").removesuffix(".name")
            contact_roles.setdefault(role, candidate.label.removesuffix("name").strip() + " details")
    for role, label in contact_roles.items():
        candidate_id = f"contact.{role}.block"
        contact_candidate = _derived_candidate(
            candidate_id=candidate_id,
            label=label,
            questions={
                "en": [
                    f"{label}: name, email and phone",
                    f"{label} in one cell",
                ],
            },
            component_ids=(
                f"contact.{role}.name",
                f"contact.{role}.email",
                f"contact.{role}.phone",
            ),
            candidates_by_id=candidates_by_id,
            render=_contact_block,
        )
        if contact_candidate is not None:
            result.append(contact_candidate)

    signer_composites = (
        (
            "questionnaire.signer.place_and_date",
            "Selected signer place and questionnaire completion date",
            {
                "en": ["Place and date in the supplier signature section"],
                "de": ["Ort und Datum im Unterschriftsfeld"],
            },
            ("questionnaire.completion.place", "questionnaire.signer.date"),
            _comma_separated,
        ),
        (
            "questionnaire.signer.function_and_name",
            "Selected signer function and name",
            {
                "en": ["Position and name in the supplier signature section"],
                "de": ["Position und Name im Unterschriftsfeld"],
            },
            ("questionnaire.signer.function", "questionnaire.signer.name"),
            _signer_function_and_name,
        ),
    )
    for candidate_id, label, questions, component_ids, render in signer_composites:
        signer_candidate = _derived_candidate(
            candidate_id=candidate_id,
            label=label,
            questions=questions,
            component_ids=component_ids,
            candidates_by_id=candidates_by_id,
            render=render,
        )
        if signer_candidate is not None:
            result.append(signer_candidate)

    result.extend(_gfsi_summary_candidates(candidates_by_id))

    return result
