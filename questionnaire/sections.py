"""Read a long form in sections: the model's document map, Knowledge by topic, section parts.

Used only when a form does not fit the model's window in one request (see
``document_agent``). The division of work:

- the **model** reads the whole document once and returns its map: where each
  section starts, its title and the Knowledge topics its questions ask about
  (``map_request`` and ``parse_map``). It decides the meaning;
- **Python** checks the references, groups whole sections into parts that fit
  the token budget (``plan_section_parts``) and gives each part its own text,
  an outline of the whole form and the Knowledge of its sections' topics
  (``window_view``, ``knowledge_for_topics``). It never decides what a question is.

When the map is missing or incomplete, a part receives *more* Knowledge (all
topics), never less, so a reading mistake can cost size but not answers.
"""

from dataclasses import dataclass, replace
import json
import re


# Always sent: identity, contacts, signer/date and the product's own identity.
ALWAYS_TOPICS = frozenset({"company", "contacts", "questionnaire_completion", "product_identity"})
# Regions of the neighbouring parts each part also reads (and may finish a question in).
OVERLAP_REGIONS = 2
# Answer locations one part may own, so its reply stays well below the output limit.
PART_TARGETS = 250
# Upper bound of parts, so even a very long form uses a bounded number of requests.
MAX_PARTS = 24
# A 40-page form has well over a hundred sections: the map is read in windows of at
# most this many regions (in parallel), so each reply stays well below its limit.
MAP_REPLY_TOKENS = 12000
MAP_WINDOW_REGIONS = 300
FORM_TYPES = ("general_supplier", "product_specification", "allergen", "facility_or_warehouse",
              "master_data", "food_safety", "ethics_or_sustainability", "other")

MAP_PROMPT = """Read the whole supplier questionnaire and return its map. Do not answer it.

sections: in document order, each part of the form with the layout region (r) where it
starts, a short title (copy the form's own heading where there is one) and the Knowledge
topics its questions ask about. Choose topics from meaning_catalogue: every topic lists
what the company's Knowledge in that topic can answer. Choose generously. A topic left out
means the answering step cannot see that Knowledge, while an extra topic costs nothing.
A section may span many regions; follow the form's own headings, numbering and page
structure. Parts the customer fills in itself (for example "for internal use only", an
approval box or a routing slip for the customer's staff) are their own section with
customer: true. Every other section has customer: false. A customer section is never
answered by the supplier.

form_types: which kinds of questionnaire this is; several may apply."""


@dataclass(frozen=True)
class Section:
    start: int                       # index into the document's regions
    title: str
    topics: frozenset[str] | None    # None = every topic (map missing or uncertain)
    customer: bool = False           # the customer completes this part; nothing is written there


@dataclass(frozen=True)
class DocumentMap:
    sections: tuple[Section, ...]
    form_types: tuple[str, ...] = ()
    issues: tuple[str, ...] = ()
    requests: int = 0                # map requests made (one per window)


@dataclass(frozen=True)
class SectionPart:
    number: int
    count: int
    own_region_ids: tuple[str, ...]       # wire IDs, the regions this part answers
    window_region_ids: tuple[str, ...]    # wire IDs, own regions plus the overlap it reads
    own_target_ids: frozenset[str]        # native IDs this part is responsible for
    field_target_ids: frozenset[str]      # own IDs plus those of the overlap after them
    topics: frozenset[str] | None         # Knowledge topics for this part; None = all
    outline: tuple[dict, ...]             # every section of the form: start region and title

    def instruction(self):
        return (f"PART {self.number} OF {self.count}. This form is long, so it is read in parts. This request "
                f"shows layout regions {self.window_region_ids[0]} to {self.window_region_ids[-1]} and answers the "
                f"questions whose FIRST answer location is in regions {self.own_region_ids[0]} to "
                f"{self.own_region_ids[-1]}. The first and last regions shown may belong to the neighbouring "
                "parts: read them for headings and context, and finish a question that starts in your part, but "
                "never start a question there. outline lists every section of the whole form. company_context "
                "holds the Knowledge for the topics of this part.")


def form_outline(document_map, packed):
    regions = packed.document["regions"]
    return tuple({"r": regions[section.start]["region_id"], "title": section.title}
                 for section in document_map.sections)


# ---------------------------------------------------------------- Knowledge by topic

def answer_topics(knowledge):
    """Each eligible answer's topic (None when its meaning names no topic)."""
    return {answer["id"]: (answer.get("meaning") or {}).get("topic")
            for answer in knowledge.context["eligible_answers"]}


def knowledge_for_topics(knowledge, topics, *, extra_answer_ids=()):
    """The same Knowledge snapshot, limited to answers of the given topics.

    Answers without a topic, the always-sent topics and ``extra_answer_ids``
    (for example the answers a draft already cites) are always kept. Answer
    references stay those of the whole snapshot, so every part and step uses
    the same IDs and Python checks each answer against the complete Knowledge.
    """
    if topics is None:
        return knowledge
    wanted = set(topics) | ALWAYS_TOPICS
    extra = set(extra_answer_ids)
    topic_of = answer_topics(knowledge)
    kept = {identifier for identifier, topic in topic_of.items()
            if topic is None or topic in wanted or identifier in extra}
    answers = [answer for answer in knowledge.context["eligible_answers"] if answer["id"] in kept]
    fact_ids = {fact for answer in answers for fact in answer.get("fact_ids", ())}
    contacts = {}
    for role, contact in knowledge.context.get("current_contacts", {}).items():
        ids = [identifier for identifier in contact["answer_ids"] if identifier in kept]
        if ids:
            contacts[role] = {**contact, "answer_ids": ids}
    context = {**knowledge.context, "eligible_answers": answers, "current_contacts": contacts,
               "fact_context": {identifier: details for identifier, details in knowledge.context["fact_context"].items()
                                if identifier in fact_ids}}
    return replace(knowledge, context=context,
                   candidates=tuple(candidate for candidate in knowledge.candidates if candidate.id in kept))


def meaning_catalogue(knowledge):
    """What each topic can answer: the labels of its eligible answers (no values)."""
    vocabulary = knowledge.context.get("topic_vocabulary", {})
    catalogue = {}
    for answer in knowledge.context["eligible_answers"]:
        topic = (answer.get("meaning") or {}).get("topic")
        if topic is None:
            continue
        entry = catalogue.setdefault(topic, {**vocabulary.get(topic, {"label": topic}), "answers": []})
        if answer["label"] not in entry["answers"]:
            entry["answers"].append(answer["label"])
    return catalogue


# ---------------------------------------------------------------- document windows

def window_view(packed, wire_region_ids):
    """The packed document limited to some regions; IDs and references unchanged."""
    keep = set(wire_region_ids)
    regions = [region for region in packed.document["regions"] if region["region_id"] in keep]
    native_sources = {wire: native for native, wire in packed.references.sources.items()}
    native_targets = {wire: native for native, wire in packed.references.targets.items()}
    wire_targets = {target["target_id"] for region in regions for target in region["targets"]}
    document = {**packed.document, "regions": regions}
    for key in ("native_contact_columns", "native_option_columns"):
        if key in packed.document:
            document[key] = {target: value for target, value in packed.document[key].items() if target in wire_targets}
    source_ids = frozenset(native_sources[identifier] for region in regions for source in region["sources"]
                           for identifier in (source["source_id"], *source["source_aliases"]))
    target_ids = frozenset(native_targets[identifier] for identifier in wire_targets)
    # The whole form may be too large for one request; a window is measured on its own.
    issues = tuple(issue for issue in packed.issues if issue.reason != "single_request_document_exceeds_limit")
    return replace(packed, document=document, source_ids=source_ids & packed.source_ids,
                   target_ids=target_ids & packed.target_ids, issues=issues)


def region_target_ids(packed, indexes):
    native = {wire: identifier for identifier, wire in packed.references.targets.items()}
    regions = packed.document["regions"]
    return frozenset(native[target["target_id"]] for index in indexes for target in regions[index]["targets"])


# Words a source must have before it can point to a page: short or common lines
# ("Yes", "Comments") appear on many pages.
PAGE_MATCH_WORDS = 3


def _words(text):
    return re.findall(r"[^\W\d_]{4,}", text.casefold())


def part_pages(packed, part, pages):
    """The rendered pages that show this part's own regions, in order.

    A line of the part (``PAGE_MATCH_WORDS`` or more longer words) points to a
    page when that page, and no other, holds all of its words; lines printed on
    several pages ("Please give details") point nowhere. Pages between the first
    and the last pointed page are included too, so no answer area in between is
    missed. Python only compares printed words here; it decides nothing about
    the questions. No page found means no pictures, never a guessed page.
    """
    own = set(part.own_region_ids)
    lines = [set(_words(source.get("text", ""))) for region in packed.document["regions"]
             if region["region_id"] in own for source in region["sources"]]
    page_words = [set(_words(page.text)) for page in pages]
    shown = set()
    for line in lines:
        if len(line) < PAGE_MATCH_WORDS:
            continue
        holding = [index for index, words in enumerate(page_words) if line <= words]
        if len(holding) == 1:
            shown.add(holding[0])
    return tuple(pages[min(shown):max(shown) + 1]) if shown else ()


# ---------------------------------------------------------------- the map request

def map_format(region_ids, topics):
    return {"type": "json_schema", "json_schema": {"name": "document_map", "strict": True, "schema": {
        "type": "object", "additionalProperties": False, "required": ["form_types", "sections"],
        "properties": {
            "form_types": {"type": "array", "items": {"type": "string", "enum": list(FORM_TYPES)}},
            "sections": {"type": "array", "minItems": 1, "items": {
                "type": "object", "additionalProperties": False, "required": ["start", "title", "topics", "customer"],
                "properties": {
                    "start": {"type": "string", "enum": list(region_ids)},
                    "title": {"type": "string", "maxLength": 160},
                    "topics": {"type": "array", "items": {"type": "string", "enum": sorted(topics) or ["none"]}},
                    "customer": {"type": "boolean"},
                }}},
        }}}}


def map_content(packed, knowledge, region_indexes, *, window_number=1, window_count=1):
    from questionnaire.discovery_payload import mapping_document_view
    regions = packed.document["regions"]
    view = window_view(packed, [regions[index]["region_id"] for index in region_indexes])
    payload = {"stage": "map", "document": mapping_document_view(view.document),
               "meaning_catalogue": meaning_catalogue(knowledge)}
    if window_count > 1:
        payload["window"] = (f"Window {window_number} of {window_count}: this request shows only part of the "
                             "form. Return the sections that start in the regions shown; a section that began "
                             "earlier continues here without a new entry.")
    return [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))}]


def parse_map(text, packed, topics, *, first_region=0):
    """Validate a map reply. Unknown references are dropped and reported, never guessed."""
    regions = packed.document["regions"]
    index_of = {region["region_id"]: index for index, region in enumerate(regions)}
    issues = []
    try:
        payload = json.loads(text)
        raw_sections = payload["sections"]
        form_types = tuple(item for item in payload.get("form_types", ()) if item in FORM_TYPES)
    except (ValueError, TypeError, KeyError):
        return DocumentMap((), (), ("document_map_invalid",))
    sections = {}
    for item in raw_sections if isinstance(raw_sections, list) else ():
        if not isinstance(item, dict) or item.get("start") not in index_of:
            issues.append("document_map_unknown_region")
            continue
        chosen = [topic for topic in item.get("topics", ()) if topic in topics]
        if len(chosen) < len(item.get("topics", ())):
            issues.append("document_map_unknown_topic")
        start = index_of[item["start"]]
        if start < first_region:
            continue
        title = " ".join(str(item.get("title", "")).split())[:160]
        previous = sections.get(start)
        merged = set(chosen) | (set(previous.topics or ()) if previous else set())
        # Two windows can report one section; either one saying "customer" protects it.
        customer = item.get("customer") is True or bool(previous and previous.customer)
        sections[start] = Section(start, title or (previous.title if previous else ""), frozenset(merged), customer)
    return DocumentMap(tuple(sections[start] for start in sorted(sections)), form_types, tuple(dict.fromkeys(issues)))


def complete_map(document_map, region_count):
    """Regions before the first mapped section get every topic, so nothing is lost."""
    sections = list(document_map.sections)
    if not sections:
        return replace(document_map, sections=(Section(0, "", None),),
                       issues=tuple(dict.fromkeys((*document_map.issues, "document_map_missing"))))
    if sections[0].start > 0:
        sections.insert(0, Section(0, "", None))
    return replace(document_map, sections=tuple(section for section in sections if section.start < region_count))


def merge_maps(maps):
    sections, form_types, issues = {}, [], []
    for document_map in maps:
        for section in document_map.sections:
            previous = sections.get(section.start)
            if previous is not None and section.customer:
                previous = replace(previous, customer=True)
            if previous is None:
                sections[section.start] = section
            elif previous.topics is None or section.topics is None:
                sections[section.start] = replace(previous, topics=None)    # unsure: every topic
            else:
                sections[section.start] = replace(previous, topics=previous.topics | section.topics)
        form_types.extend(document_map.form_types)
        issues.extend(document_map.issues)
    return DocumentMap(tuple(sections[start] for start in sorted(sections)),
                       tuple(dict.fromkeys(form_types)), tuple(dict.fromkeys(issues)))


def customer_target_ids(document_map, inventory):
    """Native answer locations inside sections the map says the customer completes."""
    count = len(inventory.regions)
    protected = set()
    for (first, last), section in zip(section_ranges(document_map, count), document_map.sections, strict=True):
        if section.customer:
            for region in inventory.regions[first:last + 1]:
                protected.update(region.target_ids)
    return frozenset(protected)


# ---------------------------------------------------------------- parts

def section_ranges(document_map, region_count):
    """(first region, last region) of each section, in order."""
    starts = [section.start for section in document_map.sections]
    ends = [*(start - 1 for start in starts[1:]), region_count - 1]
    return list(zip(starts, ends, strict=True))


def plan_section_parts(packed, document_map, fits):
    """Group whole sections into parts for which ``fits(window, topics)`` holds.

    ``fits`` builds the real request for a window of region indexes and the
    Knowledge topics and measures it. A section that does not fit alone is cut
    at region boundaries. Returns the parts, or raises ValueError when a single
    region (with its overlap) cannot fit or the form needs too many parts.
    """
    regions = packed.document["regions"]
    count = len(regions)
    # Only writable locations can become answers; read-only text anchors cost no reply.
    target_counts = [sum(1 for target in region["targets"] if target.get("writable", True)
                         and target.get("kind") != "inspection") for region in regions]
    units = []      # (first, last, topics) pieces that each fit alone
    for (first, last), section in zip(section_ranges(document_map, count), document_map.sections, strict=True):
        units.extend(_fitting_pieces(first, last, section.topics, count, fits, target_counts))
    groups = []
    for first, last, topics in units:
        if groups:
            group_first, group_last, group_topics = groups[-1]
            merged_topics = None if group_topics is None or topics is None else group_topics | topics
            own_targets = sum(target_counts[group_first:last + 1])
            if own_targets <= PART_TARGETS and fits(_window(group_first, last, count), merged_topics):
                groups[-1] = (group_first, last, merged_topics)
                continue
        groups.append((first, last, topics))
    if len(groups) > MAX_PARTS:
        raise ValueError("document_needs_too_many_parts")
    outline = form_outline(document_map, packed)
    parts = []
    for number, (first, last, topics) in enumerate(groups, start=1):
        window = _window(first, last, count)
        following = [index for index in range(last + 1, count) if regions[index]["targets"]][:OVERLAP_REGIONS]
        own = region_target_ids(packed, range(first, last + 1))
        parts.append(SectionPart(
            number, len(groups),
            tuple(regions[index]["region_id"] for index in range(first, last + 1)),
            tuple(regions[index]["region_id"] for index in window),
            own, own | region_target_ids(packed, following), topics, outline))
    return tuple(parts)


def _window(first, last, count):
    return list(range(max(0, first - OVERLAP_REGIONS), min(count, last + OVERLAP_REGIONS + 1)))


def _fitting_pieces(first, last, topics, count, fits, target_counts):
    """Cut one section into consecutive region runs that each fit and own few enough locations."""
    small = sum(target_counts[first:last + 1]) <= PART_TARGETS
    if small and fits(_window(first, last, count), topics):
        return [(first, last, topics)]
    if first == last:
        # One region is never cut: it owns all its locations, but it must fit.
        if fits(_window(first, last, count), topics):
            return [(first, last, topics)]
        raise ValueError("document_region_exceeds_budget")
    middle = (first + last) // 2
    return [*_fitting_pieces(first, middle, topics, count, fits, target_counts),
            *_fitting_pieces(middle + 1, last, topics, count, fits, target_counts)]


# ---------------------------------------------------------------- reading the map

async def read_document_map(inventory, *, knowledge, client, configuration, timeout):
    """Ask the model for the form's map; read in windows when one request cannot hold it.

    The returned map always covers the whole form (see ``complete_map``). When a
    request fails, its regions get every topic: the run continues, only larger.
    """
    from questionnaire.discovery_payload import prepare_discovery_document
    from questionnaire.model_request import request_model
    from questionnaire.request_budget import estimate_tokens, input_budget
    import asyncio

    packed = prepare_discovery_document(inventory, knowledge=knowledge)
    regions = packed.document["regions"]
    topics = set(knowledge.context.get("topic_vocabulary", {}))
    budget = input_budget(configuration, MAP_REPLY_TOKENS)

    def messages(indexes, number=1, count=1):
        return [{"role": "system", "content": MAP_PROMPT},
                {"role": "user", "content": map_content(packed, knowledge, indexes,
                                                        window_number=number, window_count=count)}]

    def windows(count):
        size = -(-len(regions) // count)
        return [list(range(max(0, start - OVERLAP_REGIONS), min(len(regions), start + size + OVERLAP_REGIONS)))
                for start in range(0, len(regions), size)]

    count = max(1, -(-len(regions) // MAP_WINDOW_REGIONS))
    while count <= MAX_PARTS and any(estimate_tokens(messages(window)) > budget for window in windows(count)):
        count += 1
    if count > MAX_PARTS:
        # Even the map does not fit in a bounded number of windows: no map, every topic.
        return complete_map(DocumentMap((), (), ("document_map_too_large",)), len(regions))
    plan = windows(count)

    async def read(number, indexes):
        region_ids = [regions[index]["region_id"] for index in indexes]
        reply = await request_model(client=client, configuration=configuration,
            messages=messages(indexes, number, len(plan)), response_format=map_format(region_ids, topics),
            timeout=timeout, max_tokens=MAP_REPLY_TOKENS, allow_partial=False)
        first = indexes[0] + (OVERLAP_REGIONS if number > 1 else 0)
        # A window without a usable map gives its regions every topic.
        unread = Section(first, "", None)
        if reply.text is None:
            reasons = ("document_map_failed",) + ((reply.reason,) if reply.reason else ())
            return DocumentMap((unread,), (), reasons)
        result = parse_map(reply.text, packed, topics, first_region=first)
        if not result.sections or result.sections[0].start > first:
            result = replace(result, sections=(unread, *result.sections))
        return result

    results = await asyncio.gather(*(read(number, indexes) for number, indexes in enumerate(plan, start=1)))
    return replace(complete_map(merge_maps(results), len(regions)), requests=len(plan))
