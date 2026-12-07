"""Split a large form's first proposal into parts that run at the same time.

One proposal request writes every question of the form. On a large form that
reply gets long enough to hit the time or token limit, and every question after
the cut is lost. So a large form is proposed in parts:

- every part request still reads the WHOLE document and the full Knowledge, so
  the model understands each question in the context of the complete form;
- a part only writes the questions whose first answer location lies in its own
  regions (a region is one row or paragraph of the native layout);
- it may also use the next few locations after its own regions, so a question
  near the end of its part can still be mapped completely.

Python only cuts the document by size, at region boundaries. The model still
decides what each question is and which answer locations belong to it.
"""

from dataclasses import dataclass, replace
import math

from models.interpretation import DocumentInterpretation
from models.processing import TargetCoverage
from questionnaire.discovery_payload import DiscoveryIssue
from questionnaire.interpretation import validate_interpretation
from questionnaire.response_targets import targets_overlap


# Answer locations per part. Forms up to this size keep one proposal request.
PART_TARGETS = 250
MAX_PARTS = 4
# Regions after a part's own regions that it may use to finish a question.
MARGIN_REGIONS = 2


@dataclass(frozen=True)
class ProposalPart:
    number: int                         # 1-based, for the instruction
    count: int
    own_target_ids: frozenset[str]      # native IDs this part is responsible for
    field_target_ids: frozenset[str]    # own IDs plus the margin after them
    first_region: str                   # wire region IDs, as the model sees them
    last_region: str

    def instruction(self):
        return (f"PART {self.number} OF {self.count}. This form is large, so {self.count} requests read "
                "this same complete document at the same time and each writes one part. In this request "
                f"return fields ONLY for questions whose FIRST answer location is in layout regions "
                f"{self.first_region} to {self.last_region}. The other requests handle the rest of the "
                "form. The schema also offers the first few answer locations after your part, only so a "
                "question that starts in your part can be mapped completely; never start a question "
                "there. Read the whole document for headings, instructions, conditions and context, and "
                "continue to the end of your part.")


def plan_parts(packed, *, part_targets=None, max_parts=None, margin=None):
    """Cut the layout into a few contiguous parts of similar size.

    Returns an empty tuple when one request is enough. The limits default to the
    module constants, read at call time so tests can lower them.
    """
    part_targets = part_targets or PART_TARGETS
    max_parts = max_parts or MAX_PARTS
    margin = MARGIN_REGIONS if margin is None else margin
    native = {wire: identifier for identifier, wire in packed.references.targets.items()}
    regions = [(region["region_id"], [native[target["target_id"]] for target in region["targets"]])
               for region in packed.document["regions"]]
    total = sum(len(targets) for _, targets in regions)
    count = min(max_parts, math.ceil(total / part_targets))
    if count <= 1:
        return ()
    # Each region goes to the part in which its middle falls, so the parts stay
    # in document order and hold about total / count answer locations each.
    groups = [[] for _ in range(count)]
    before = 0
    for index, (_, targets) in enumerate(regions):
        middle = before + len(targets) / 2
        groups[min(count - 1, int(middle * count / total))].append(index)
        before += len(targets)
    groups = [group for group in groups if any(regions[index][1] for index in group)]
    if len(groups) <= 1:
        return ()
    parts = []
    for number, group in enumerate(groups, start=1):
        own = frozenset(identifier for index in group for identifier in regions[index][1])
        following = [index for index in range(group[-1] + 1, len(regions)) if regions[index][1]][:margin]
        extra = frozenset(identifier for index in following for identifier in regions[index][1])
        parts.append(ProposalPart(number, len(groups), own, own | extra,
                                  regions[group[0]][0], regions[group[-1]][0]))
    return tuple(parts)


def merge_parts(parts, results, *, inventory, packed):
    """Join the part results into one proposal, as if one request had made it.

    A question belongs to the part in which its first answer location lies. When
    a question from the margin of one part overlaps a question of the next part,
    the earlier one is kept (it was mapped from its start) and the later one is
    held for review, so no location receives two answers.
    """
    targets = {target.target_id: target for target in inventory.targets}
    order = {identifier: index for index, identifier in enumerate(dict.fromkeys(
        identifier for region in inventory.regions for identifier in region.target_ids))}

    def first_target(proposal):
        return min(proposal.target_ids, key=order.__getitem__)

    candidates = []   # (first location, part index, local question ID, proposal)
    for index, (part, result) in enumerate(zip(parts, results, strict=True)):
        for local_id, proposal in zip(result.question_ids, result.interpretation.fields, strict=True):
            first = first_target(proposal)
            if first in part.own_target_ids:   # otherwise another part owns it
                candidates.append((order[first], index, local_id, proposal))
    candidates.sort(key=lambda item: item[0])

    kept, conflicts = [], []
    for item in candidates:
        proposal = item[3]
        clash = any(targets_overlap(targets[left], targets[right])
                    for _, _, _, accepted in kept
                    for left in accepted.target_ids for right in proposal.target_ids)
        (conflicts if clash else kept).append(item)

    fields = tuple(proposal for _, _, _, proposal in kept)
    new_ids = {(index, local_id): f"Q{number + 1}" for number, (_, index, local_id, _) in enumerate(kept)}

    coverage = {}
    for part, result in zip(parts, results):
        for item in result.coverage:
            if item.target_id in part.own_target_ids:
                coverage[item.target_id] = replace(item, question_id=None)
    for _, _, _, proposal in conflicts:
        for identifier in proposal.target_ids:
            coverage[identifier] = TargetCoverage(identifier, "needs_review", "agent_part_boundary_conflict")
    for number, proposal in enumerate(fields):
        for identifier in proposal.target_ids:
            preserved = targets[identifier].current_selected
            coverage[identifier] = TargetCoverage(identifier, "preserved" if preserved else "mapped",
                                                   question_id=f"Q{number + 1}")
    # A location its own part mapped into a question that was dropped here has
    # no question any more; it stays visibly open for the correction step.
    for identifier, item in coverage.items():
        if item.state in {"mapped", "preserved"} and item.question_id is None:
            coverage[identifier] = TargetCoverage(identifier, "needs_review", "agent_part_boundary_conflict")

    issues = []
    for index, result in enumerate(results):
        local_ids = set(result.question_ids)
        for issue in result.issues:
            local = [identifier for identifier in issue.reference_ids if identifier in local_ids]
            if not local:
                issues.append(issue)
                continue
            renamed = [new_ids[(index, identifier)] for identifier in local if (index, identifier) in new_ids]
            if renamed:   # issues of a dropped question are no longer relevant
                others = [identifier for identifier in issue.reference_ids if identifier not in local_ids]
                issues.append(replace(issue, reference_ids=(*renamed, *others)))
    if conflicts:
        issues.append(DiscoveryIssue("agent_part_boundary_conflict"))
    if fields:
        issues = [issue for issue in issues if issue.reason != "no_questions_interpreted"]

    rejected = {}
    for part, result in zip(parts, results):
        for record in result.rejected_mappings:
            if first_target(record.proposal) in part.own_target_ids:
                rejected[record.record_id] = record

    interpretation = DocumentInterpretation(fields=fields)
    validated = validate_interpretation(inventory, interpretation, minimum_confidence=0,
        offered_source_ids=packed.source_ids, offered_target_ids=packed.target_ids)
    first = results[0]
    return replace(first, interpretation=interpretation, validated=validated,
        issues=tuple(dict.fromkeys(issues)),
        response_complete=all(result.response_complete for result in results),
        attempted_calls=sum(result.attempted_calls for result in results),
        elapsed_seconds=max(result.elapsed_seconds for result in results),
        coverage=tuple(coverage[identifier] for identifier in sorted(coverage, key=order.__getitem__)),
        question_ids=tuple(new_ids[(index, local)] for _, index, local, _ in kept),
        request_counts=(("combined", sum(result.attempted_calls for result in results)),),
        image_pages_submitted=sum(result.image_pages_submitted for result in results),
        request_statistics=tuple(item for result in results for item in result.request_statistics),
        rejected_mappings=tuple(rejected.values()), removed_question_ids=(), repaired_question_ids=())
