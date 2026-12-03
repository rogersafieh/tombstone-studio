"""API schemas and ground-truth field rules.

Integrity rules (enforced on every save, not only on verification):
  * A field marked ``unreadable`` or ``not_present`` must have an empty value.
    The tool never stores guessed text for information that cannot be read.
  * A field marked ``legible`` or ``partially_legible`` must contain text.
  * A photo can only be marked ``verified`` when every field has an explicit
    state (nothing left ``unset``).
"""
from __future__ import annotations

import unicodedata
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

ILLEGIBLE_MARKER = "[؟]"  # recommended placeholder for illegible segments


class FieldState(str, Enum):
    UNSET = "unset"
    LEGIBLE = "legible"
    PARTIALLY_LEGIBLE = "partially_legible"
    UNREADABLE = "unreadable"
    NOT_PRESENT = "not_present"


EMPTY_STATES = {FieldState.UNREADABLE, FieldState.NOT_PRESENT}
TEXT_STATES = {FieldState.LEGIBLE, FieldState.PARTIALLY_LEGIBLE}


class Calendar(str, Enum):
    HIJRI = "hijri"
    GREGORIAN = "gregorian"
    HEBREW = "hebrew"
    UNKNOWN = "unknown"


class Language(str, Enum):
    """Language of the inscription, set manually by the annotator (never auto-classified)."""

    UNSET = "unset"
    ARABIC = "arabic"
    HEBREW = "hebrew"
    MIXED = "mixed"
    UNKNOWN = "unknown"


class Status(str, Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    VERIFIED = "verified"


def normalize_text(value: str) -> str:
    """Canonical Unicode (NFC) and trimmed outer whitespace / trailing spaces per line.

    Characters themselves are never altered: diacritics, hamza forms and
    letter variants are preserved exactly as typed.
    """
    value = unicodedata.normalize("NFC", value or "").replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in value.split("\n")).strip()


class FieldValue(BaseModel):
    value: str = Field(default="", max_length=20000)
    state: FieldState = FieldState.UNSET

    @field_validator("value")
    @classmethod
    def _normalize(cls, v: str) -> str:
        return normalize_text(v)

    @model_validator(mode="after")
    def _consistency(self) -> "FieldValue":
        if self.state in EMPTY_STATES and self.value:
            raise ValueError(
                f"A field marked '{self.state.value}' must be empty; "
                "do not record guessed text for unreadable or missing information."
            )
        if self.state == FieldState.UNSET and self.value:
            # Typing into an unset field implies it was read.
            self.state = FieldState.LEGIBLE
        return self


class DateFieldValue(FieldValue):
    calendar: Calendar = Calendar.UNKNOWN


class DateRole(str, Enum):
    BIRTH = "birth"
    DEATH = "death"
    OTHER = "other"


class AdditionalDate(BaseModel):
    """A further date on the stone, e.g. the death date repeated in a second calendar."""

    role: DateRole = DateRole.OTHER
    calendar: Calendar = Calendar.UNKNOWN
    value: str = Field(default="", max_length=200)
    state: Literal["legible", "partially_legible", "unreadable"] = "legible"

    @field_validator("value")
    @classmethod
    def _normalize(cls, v: str) -> str:
        return normalize_text(v)

    @model_validator(mode="after")
    def _consistency(self) -> "AdditionalDate":
        if self.state == "unreadable" and self.value:
            raise ValueError("An additional date marked 'unreadable' must be empty.")
        if self.state != "unreadable" and not self.value:
            raise ValueError("An additional date needs its text, or mark it as unreadable.")
        return self


class AnnotationFields(BaseModel):
    language: Language = Language.UNSET
    full_name: FieldValue = Field(default_factory=FieldValue)
    birth_date: DateFieldValue = Field(default_factory=DateFieldValue)
    death_date: DateFieldValue = Field(default_factory=DateFieldValue)
    inscription: FieldValue = Field(default_factory=FieldValue)
    grave_id: FieldValue = Field(default_factory=FieldValue)
    additional_dates: list[AdditionalDate] = Field(default_factory=list, max_length=12)
    notes: str = Field(default="", max_length=20000)

    @field_validator("notes")
    @classmethod
    def _normalize_notes(cls, v: str) -> str:
        return normalize_text(v)


class AnnotationUpdate(AnnotationFields):
    expected_version: int | None = Field(
        default=None, description="Optimistic-concurrency guard; reject if stale."
    )


class VersionGuard(BaseModel):
    expected_version: int | None = None


class ReviewDecision(str, Enum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    CORRECTED = "corrected"


ReviewTarget = Literal[
    "language", "full_name", "birth_date", "death_date", "inscription", "additional_dates"
]


class PredictionReviewRequest(BaseModel):
    """A human decision on one predicted value.

    ``source`` names the predicted value ("full_name", "dates[1]", ...). ``target`` is the
    ground-truth field it is applied to (a predicted date can go to birth, death or additional
    dates). ``accepted`` applies the predicted value unchanged (taken from the stored
    prediction, not from the client). ``corrected`` applies ``value`` as edited by the human.
    ``rejected`` records the decision and changes nothing.
    """

    source: str = Field(min_length=1, max_length=40)
    target: ReviewTarget
    decision: ReviewDecision
    value: dict | None = None
    expected_version: int | None = None


class LegacyReviewRequest(BaseModel):
    """A human decision on one legacy value (see ``services.legacy``).

    ``accepted`` applies the value stored in the legacy record (never one sent by the client),
    ``edited`` applies ``value`` as typed by the human, ``rejected`` records the decision and changes
    nothing, ``reset`` withdraws an earlier rejection / acceptance marker in the panel (an applied
    value stays in the annotation and its history). ``replace`` confirms overwriting a different
    value that is already in the annotation.
    """

    item_key: str = Field(min_length=1, max_length=60)
    decision: Literal["accepted", "edited", "rejected", "reset"]
    target: Literal["full_name", "birth_date", "death_date", "inscription", "grave_id", "additional_dates", "notes"] | None = None
    value: dict | None = None
    expected_version: int | None = None
    replace: bool = False


class LegacyImportRequest(BaseModel):
    path: str | None = Field(default=None, max_length=1000)


class ExtractRequest(BaseModel):
    provider: str | None = None
    force: bool = Field(default=False, description="Run again even if a cached prediction exists.")
    max_side: int | None = Field(default=None, ge=512, le=3072)


class Annotation(AnnotationFields):
    photo_id: int
    status: Status
    annotator: str | None
    version: int
    created_at: str
    updated_at: str
    verified_at: str | None
    verified_by: str | None = None


class PhotoSummary(BaseModel):
    id: int
    legacy_records: int = 0
    ai_draft: bool = False  # an AI draft was written into this annotation (staff only; see ai_drafts)
    assignment_status: str | None = None
    assignee: str | None = None
    file_name: str
    relative_path: str
    status: Status
    language: Language
    cemetery_id: int | None
    cemetery: str | None
    edit_kind: str | None
    full_name: str
    width: int | None
    height: int | None
    updated_at: str
    position: int


class Neighbors(BaseModel):
    prev_id: int | None
    next_id: int | None
    next_unverified_id: int | None
    position: int
    total: int


class PhotoSource(BaseModel):
    path: str
    file_name: str
    cemetery_name: str | None
    first_seen_at: str
    available: bool


class Counterpart(BaseModel):
    """The other half of an iPhone original/edited pair (IMG_1234 <-> IMG_E1234)."""

    id: int
    file_name: str
    edit_kind: str
    status: Status


class PhotoDetail(BaseModel):
    id: int
    sha256: str
    file_name: str
    original_path: str
    relative_path: str
    source_folder: str
    file_size: int
    format: str
    width: int | None
    height: int | None
    captured_at: str | None
    imported_at: str
    file_available: bool
    cemetery_id: int | None
    cemetery: str | None
    edit_kind: str | None
    sources: list[PhotoSource]
    counterparts: list[Counterpart]
    annotation: Annotation
    neighbors: Neighbors
    # Multi-user workflow (see services.workflow): the active assignment, who holds the editing
    # lock, and what the requesting user may do with this photo.
    assignment: dict | None = None
    lock: dict | None = None
    permissions: dict | None = None
    # Provenance of an automatic AI draft (model, time, fields); None for annotators and untouched photos.
    ai_draft: dict | None = None


class CemeteryMode(str, Enum):
    FOLDER = "folder"  # cemetery = name of the folder that directly contains the photo
    FIXED = "fixed"  # every photo gets `cemetery_name`
    NONE = "none"  # leave unassigned


class ImportRequest(BaseModel):
    folder: str = Field(min_length=1)
    recursive: bool = False
    cemetery_mode: CemeteryMode = CemeteryMode.FOLDER
    cemetery_name: str | None = Field(default=None, max_length=200)
    only_folders: list[str] | None = Field(
        default=None, description="Relative sub-folder paths to include (None = all)."
    )
    link_existing_only: bool = Field(
        default=False,
        description="Do not add new photos; only record sources/cemeteries for already-imported ones.",
    )

    @model_validator(mode="after")
    def _fixed_needs_name(self) -> "ImportRequest":
        if self.cemetery_mode == CemeteryMode.FIXED and not (self.cemetery_name or "").strip():
            raise ValueError("cemetery_name is required when cemetery_mode is 'fixed'")
        return self


class ImportError_(BaseModel):
    file: str
    error: str


class ImportResult(BaseModel):
    folder: str
    scanned: int
    added: int
    relocated: int
    duplicates: int
    skipped_new: int
    excluded: int
    cemeteries_assigned: int
    sources_recorded: int
    unsupported: int
    errors: list[ImportError_]
    total_photos: int


class ValidationProblem(BaseModel):
    field: str
    message: str


ExportFormat = Literal["json", "jsonl"]
