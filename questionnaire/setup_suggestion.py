"""Suggest the responding company and the products from the questionnaire itself.

One small model request reads the form's text (no company values) and a short
catalog of the company's legal entities and products. It must quote the words it relies
on. Python keeps a suggestion only when its ID exists in the catalog and its
quote really appears in the form. The employee confirms every suggestion in the
setup screen; nothing is applied silently, and an unclear form gets no
suggestion at all.
"""

from dataclasses import dataclass, field
import json

SUGGESTION_REPLY_TOKENS = 600
MAX_DOCUMENT_CHARS = 120_000      # about 40k tokens; the start of a form identifies its setup
MAX_QUOTE_CHARS = 200

SUGGESTION_PROMPT = """You help an employee of the company set up a supplier questionnaire before it is filled.
Read the questionnaire text and decide two things, using only the catalog given.

1. respondent: which of the company's legal entities answers this form.
   - US signs (W-9, ACH or routing number, USD, a "State" and "Zip Code" address,
     a US customer) -> the entity whose country is the United States.
   - European signs (EU VAT ID, IBAN, EUR, a German or other European customer,
     German, Italian or Polish wording) -> the entity whose country is in Europe.
   - A form only about one factory may point to the company operating it, but only
     when the form itself names that company or its town.
   Packaging, product, allergen or legal text is never evidence for the company.
   If nothing in the form points to one company, return null.
2. products: the company's products the form is about. Only products the form names
   or clearly describes ("washed Arabica, screen 17/18", "decaf beans"); use
   the most specific catalog product that the form names. A product that appears
   only inside a list (for example an allergen list) does not count. A general
   company or vendor form names no product: return [].

For every choice first copy a short exact quote (a few words) from the form, then
say in one short sentence why it shows the choice, then give the ID. Never guess."""


@dataclass(frozen=True)
class SetupSuggestion:
    respondent_id: str | None = None
    respondent_quote: str | None = None
    products: tuple[tuple[str, str], ...] = ()          # (product ID, quote)
    issues: tuple[str, ...] = field(default=())


def document_text(inventory, limit=MAX_DOCUMENT_CHARS):
    """The visible text of the form, each distinct line once; (text, cut short?)."""
    seen, lines = set(), []
    for source in inventory.sources:
        text = " ".join(source.text.split())
        if source.hidden or source.has_formula or not text or text in seen:
            continue
        seen.add(text)
        lines.append(text)
    text = "\n".join(lines)
    return text[:limit], len(text) > limit


def setup_catalog(knowledge):
    """Companies with their country and city, and products with their aliases."""
    def place(entity_id, predicate):
        for fact in knowledge.facts.values():
            if (fact.subject.kind == "entity" and fact.subject.id == entity_id and fact.predicate == predicate
                    and fact.approval.status == "approved"):
                return str(fact.value.data)
        return None

    companies = [{"id": identifier, "name": entity.name, "aliases": list(entity.aliases),
                  "description": entity.description, "country": place(identifier, "organization.address.country"),
                  "city": place(identifier, "organization.address.city")}
                 for identifier, entity in knowledge.catalog.entities.items()]
    products = [{"id": identifier, "name": product.name, "aliases": list(product.aliases),
                 "variant_of": product.parent_id}
                for identifier, product in knowledge.catalog.products.items()]
    return {"companies": companies, "products": products}


def suggestion_format(company_ids, product_ids):
    quote = {"type": "string", "maxLength": MAX_QUOTE_CHARS}
    reason = {"type": "string", "maxLength": 200}
    return {"type": "json_schema", "json_schema": {"name": "setup_suggestion", "strict": True, "schema": {
        "type": "object", "additionalProperties": False, "required": ["respondent", "products"],
        "properties": {
            "respondent": {"anyOf": [{"type": "null"}, {
                "type": "object", "additionalProperties": False, "required": ["quote", "reason", "id"],
                "properties": {"quote": quote, "reason": reason,
                               "id": {"type": "string", "enum": sorted(company_ids)}}}]},
            "products": {"type": "array", "maxItems": 6, "items": {
                "type": "object", "additionalProperties": False, "required": ["quote", "reason", "id"],
                "properties": {"quote": quote, "reason": reason,
                               "id": {"type": "string", "enum": sorted(product_ids) or ["none"]}}}},
        }}}}


def _normal(text):
    return " ".join(text.casefold().split())


def quote_in_form(quote, text):
    """A quote counts only when it is copied from the form (spacing and case may differ)."""
    quote = _normal(quote or "")
    return len(quote) >= 3 and quote in _normal(text)


def parse_suggestion(reply_text, *, text, company_ids, product_ids):
    """Keep only suggestions with a known ID and a quote that really is in the form."""
    try:
        data = json.loads(reply_text)
    except (TypeError, ValueError):
        return SetupSuggestion(issues=("setup_suggestion_unreadable",))
    issues = []
    respondent = data.get("respondent") if isinstance(data, dict) else None
    respondent_id = respondent_quote = None
    if isinstance(respondent, dict):
        if respondent.get("id") in company_ids and quote_in_form(respondent.get("quote"), text):
            respondent_id, respondent_quote = respondent["id"], respondent["quote"].strip()
        else:
            issues.append("setup_suggestion_respondent_unproven")
    products = []
    for item in (data.get("products") or []) if isinstance(data, dict) else []:
        if (isinstance(item, dict) and item.get("id") in product_ids and quote_in_form(item.get("quote"), text)
                and item["id"] not in {identifier for identifier, _ in products}):
            products.append((item["id"], item["quote"].strip()))
        else:
            issues.append("setup_suggestion_product_unproven")
    return SetupSuggestion(respondent_id, respondent_quote, tuple(products), tuple(dict.fromkeys(issues)))


async def suggest_setup(inventory, *, knowledge, client, configuration, timeout=60):
    """One small request: which company answers the form, and which products it is about."""
    from questionnaire.model_request import request_model
    text, cut = document_text(inventory)
    catalog = setup_catalog(knowledge)
    company_ids = {item["id"] for item in catalog["companies"]}
    product_ids = {item["id"] for item in catalog["products"]}
    payload = {"catalog": catalog, "questionnaire_text": text}
    reply = await request_model(client=client, configuration=configuration,
        messages=[{"role": "system", "content": SUGGESTION_PROMPT},
                  {"role": "user", "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]}],
        response_format=suggestion_format(company_ids, product_ids), timeout=timeout,
        max_tokens=SUGGESTION_REPLY_TOKENS, allow_partial=False)
    notes = ("setup_suggestion_read_start_only",) if cut else ()
    if reply.text is None:
        return SetupSuggestion(issues=(*notes, "setup_suggestion_failed",
                                       *((reply.reason,) if reply.reason else ())))
    result = parse_suggestion(reply.text, text=text, company_ids=company_ids, product_ids=product_ids)
    return SetupSuggestion(result.respondent_id, result.respondent_quote, result.products, (*notes, *result.issues))

