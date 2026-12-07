"""Typed records of what an employee changed in an exported questionnaire."""

from dataclasses import dataclass
from enum import Enum


class ChangeKind(str, Enum):
    """How the exported answer differs from the engine's draft at one position."""

    UNCHANGED = "unchanged"        # same answer, or both blank
    FORMAT_ONLY = "format_only"    # same value written differently
    NEW = "new"                    # the engine left it blank, the employee filled it
    CHANGED = "changed"            # the employee replaced the engine's answer
    CLEARED = "cleared"            # the employee removed the engine's answer


class NeverLearn(str, Enum):
    """Answers that belong to one questionnaire only, whatever the employee wrote."""

    DATE_OF_FILLING = "date_of_filling"
    PROTECTED = "protected"        # signature, stamp or bank details: always manual
    RUN_VALUE = "run_value"        # the engine's own per-run answer, such as the signing date


@dataclass(frozen=True)
class ReviewChange:
    """One answer position of the form, before and after the employee's review.

    ``position`` is a stable native ID: a text slot (``t0.r4.c1``) or the row of
    a choice group. ``field_index`` and ``fact_ids`` say which engine question
    and Knowledge facts produced the draft answer, when there was one.
    """

    position: str
    kind: str                      # "text" or "choice"
    question: str
    engine_answer: str
    final_answer: str
    change: ChangeKind
    field_index: int | None = None
    fact_ids: tuple[str, ...] = ()
    never_learn: NeverLearn | None = None
    answer_id: str = ""            # the engine's answer, e.g. "contact.quality.name" (learning/holders.py)

    @property
    def learnable(self) -> bool:
        return self.change in {ChangeKind.NEW, ChangeKind.CHANGED, ChangeKind.CLEARED} and self.never_learn is None


class LearningAction(str, Enum):
    """What the model thinks one change means for Knowledge."""

    SAVE_FACT = "save_fact"                    # a value for a known meaning (new or replacing)
    NEW_MEANING = "new_meaning"                # a kind of question Knowledge has no meaning for
    ONLY_THIS_QUESTIONNAIRE = "only_this_questionnaire"
    CONTACT_SWAP = "contact_swap"              # another current employee chosen for this form
    ATTACHMENT_REFERENCE = "attachment_reference"   # "PROVIDED", "see attachment"


class AppliesTo(str, Enum):
    """How widely a learned value applies; Python turns it into the run's IDs."""

    COMPANY = "company"        # the meaning's company or factory, for every form
    PRODUCT = "product"        # only for one of the run's products
    CUSTOMER = "customer"      # only for this form's customer


@dataclass(frozen=True)
class NewMeaning:
    label: str
    topic: str
    subject_role: str
    response_type: str          # "text", "boolean" or "number"


@dataclass(frozen=True)
class LearningProposal:
    """The model's reading of one change. Python checks it before anyone sees it."""

    change_id: str
    action: LearningAction
    reason: str
    meaning_id: str | None = None
    new_meaning: NewMeaning | None = None
    value: str | None = None
    applies_to: AppliesTo = AppliesTo.COMPANY
    product_id: str | None = None
