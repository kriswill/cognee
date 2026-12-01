import json
import math
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from cognee.modules.engine.models.node_set import InvalidNodeSetError, validate_node_set_names
from cognee.tasks.ingestion.exceptions import (
    ExternalMetadataCountMismatchError,
    InvalidExternalMetadataError,
    InvalidImportanceWeightError,
    InvalidLabelsError,
    LabelCountMismatchError,
)


@dataclass
class DataItem:
    data: Any
    label: str | None = None
    external_metadata: dict | None = field(default=None)
    # System-derived metadata (e.g. DLT source stamps) persisted to
    # Data.system_metadata — never merged with user external_metadata.
    system_metadata: dict | None = field(default=None)
    data_id: UUID | None = None
    # Item-level node_set (e.g. a document-mode dlt row's own labels). Unioned
    # with the call-level node_set in ingest_data, not merged here — this
    # field only carries the item's own contribution.
    node_set: list[str] | None = None
    # Item-level importance weight, 0 to 1 (e.g. an imported memory's ``weight``).
    # Replaces the call-level importance_weight for this item; None keeps it.
    # Over HTTP it arrives as an ``importance_weight`` key in the item's
    # external_metadata entry, which pair_labels_with_data lifts into this field.
    importance_weight: float | None = None
    # When True, ``data`` (a str) is stored verbatim as a text document and
    # never interpreted as an http(s) URL, an s3:// path, or a local file
    # path. Set this on any DataItem whose text came from a field the caller
    # does not control (e.g. a synced document's body), since such text can
    # legitimately be just a URL or an existing path, and reading it as one
    # would fetch or read something the caller never asked to ingest.
    literal_text: bool = False
    # When True, ``data`` (a str) is a file path cognee produced itself, a
    # document of a repository it cloned from an admitted URL, so the
    # server-path gate (ACCEPT_LOCAL_FILE_PATH) does not apply: the caller
    # named a URL, never this path. Only ``resolve_data_directories`` sets it.
    cognee_path: bool = False


# The external_metadata key a part's importance travels in over HTTP. Lifted out
# into DataItem.importance_weight and stored on the Data row's importance_weight
# column, never in external_metadata: the column is what documents and chunks
# take their weight from, and a second copy in the metadata could disagree with it.
IMPORTANCE_WEIGHT_KEY = "importance_weight"

# The external_metadata key a part's own node sets travel in over HTTP. Lifted out
# into DataItem.node_set, which ingest_data combines with the request's node_set
# (the request's first, then the part's, without repeats) and stores, metadata
# copy included. Lifting it before the merge is what makes the key safe: left in
# the entry, the stored copy of the combined set would overwrite it.
NODE_SET_KEY = "node_set"


def _validate_node_set(value: Any, position: int) -> list[str]:
    """``value`` as a list of node-set names, or InvalidNodeSetError naming the
    entry (counted from 1)."""
    try:
        return validate_node_set_names(value) or []
    except InvalidNodeSetError as error:
        raise InvalidNodeSetError(f"external_metadata entry {position}: {error.message}")


def _validate_importance_weight(value: Any, position: int) -> float:
    """``value`` as a weight from 0 to 1, or InvalidImportanceWeightError naming
    the entry (counted from 1)."""
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not 0 <= value <= 1
    ):
        raise InvalidImportanceWeightError(
            f"external_metadata entry {position}: importance_weight must be a number "
            f"from 0 to 1, got {value!r}."
        )
    return float(value)


def parse_labels(labels: str | None) -> list[str | None] | None:
    """Parse the ``labels`` form field into per-file label entries.

    The canonical format is a JSON array of strings ('["finance", "people", ""]'),
    sent as one part because multipart clients cannot reliably repeat array
    form fields (swagger-api/swagger-ui#10221). The comma-separated form
    ("finance,people,") is accepted equivalently because Swagger UI rewrites a
    typed JSON array of strings into exactly that before sending. Any value
    that does not parse as a JSON array is read as comma-separated, so a label
    cannot contain a comma unless the client sends real JSON.

    Returns None when the field is absent or blank.

    Raises:
        InvalidLabelsError: If a JSON array contains non-string entries.
    """
    if labels is None or not labels.strip():
        return None
    try:
        parsed = json.loads(labels)
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, list):
        if not all(entry is None or isinstance(entry, str) for entry in parsed):
            raise InvalidLabelsError()
        return parsed
    return [segment.strip() for segment in labels.split(",")]


def parse_external_metadata(
    external_metadata: str | None,
) -> list[dict | None] | None:
    """Parse the ``external_metadata`` form field: a JSON array of objects.

    Same wire convention as ``labels``: one JSON-encoded string, paired
    positionally with the uploaded files, ``null`` (or ``{}``) to skip a file.

    Two keys of an entry are the item's own settings rather than metadata, and
    ``pair_labels_with_data`` lifts them out: ``importance_weight`` (a number
    from 0 to 1) and ``node_set`` (a list of names, combined with the request's
    node_set).

    Returns None when the field is absent or blank.

    Raises:
        InvalidExternalMetadataError: If the value is not valid JSON or not an
            array of objects/nulls.
        InvalidImportanceWeightError: If an entry's ``importance_weight`` is not a
            number from 0 to 1.
        InvalidNodeSetError: If an entry's ``node_set`` is not a list of names.
    """
    if external_metadata is None or not external_metadata.strip():
        return None
    try:
        parsed = json.loads(external_metadata)
    except json.JSONDecodeError as error:
        raise InvalidExternalMetadataError(f"external_metadata is not valid JSON: {error}")
    if not isinstance(parsed, list) or not all(
        entry is None or isinstance(entry, dict) for entry in parsed
    ):
        raise InvalidExternalMetadataError()
    for position, entry in enumerate(parsed, start=1):
        if entry and NODE_SET_KEY in entry:
            _validate_node_set(entry[NODE_SET_KEY], position)
        if entry and IMPORTANCE_WEIGHT_KEY in entry:
            _validate_importance_weight(entry[IMPORTANCE_WEIGHT_KEY], position)
    return parsed


def pair_labels_with_data(
    data: list | None,
    labels: list[str | None] | None,
    external_metadata: list[dict | None] | None = None,
) -> list | None:
    """Pair per-item labels and external metadata with data items as DataItems.

    Both attribute lists pair positionally: the Nth entry applies to the Nth
    data item. An empty label (``""``/``None``) or empty metadata entry
    (``{}``/``None``) leaves that item's attribute unset, and either list may
    be omitted entirely. With no non-empty entry in either list the data is
    returned unchanged; otherwise each provided list's length must match the
    item count — a partial list is ambiguous. A metadata entry's
    ``importance_weight`` and ``node_set`` become the item's own and leave the
    metadata.

    Raises:
        LabelCountMismatchError: If any label is provided and the counts differ.
        ExternalMetadataCountMismatchError: If any metadata entry is provided
            and the counts differ.
    """
    normalized_labels = [(entry or None) for entry in (labels or [])]
    normalized_metadata = [(entry or None) for entry in (external_metadata or [])]
    has_labels = any(normalized_labels)
    has_metadata = any(normalized_metadata)
    if not has_labels and not has_metadata:
        return data

    item_count = len(data or [])
    if has_labels and len(normalized_labels) != item_count:
        raise LabelCountMismatchError(
            f"Provide one label per data item (uploads first, then raw_data entries): "
            f"got {len(normalized_labels)} labels for {item_count} items."
        )
    if has_metadata and len(normalized_metadata) != item_count:
        raise ExternalMetadataCountMismatchError(
            f"Provide one external_metadata entry per data item (uploads first, then "
            f"raw_data entries): got {len(normalized_metadata)} entries for {item_count} items."
        )

    if not has_labels:
        normalized_labels = [None] * item_count
    if not has_metadata:
        normalized_metadata = [None] * item_count
    items = []
    for position, (item, label, metadata) in enumerate(
        zip(data, normalized_labels, normalized_metadata), start=1
    ):
        weight = None
        node_set = None
        if metadata and (IMPORTANCE_WEIGHT_KEY in metadata or NODE_SET_KEY in metadata):
            metadata = dict(metadata)
            if IMPORTANCE_WEIGHT_KEY in metadata:
                weight = _validate_importance_weight(metadata.pop(IMPORTANCE_WEIGHT_KEY), position)
            if NODE_SET_KEY in metadata:
                node_set = _validate_node_set(metadata.pop(NODE_SET_KEY), position)
        items.append(
            DataItem(
                data=item,
                label=label,
                # An entry that carried only these keys leaves no metadata, the
                # same as a null entry: an existing row keeps what it has.
                external_metadata=metadata or None,
                node_set=node_set,
                importance_weight=weight,
            )
        )
    return items
