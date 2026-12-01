"""The ontology a dataset names, for extraction on that dataset when a call names none.

Uploaded ontologies are stored per account (``cognee/api/v1/ontologies``), so a
cognify run used one only when its caller named a key its own account had
uploaded: other accounts' writes to the dataset, and the cognify runs improve
starts itself, extracted without it. A dataset's configuration can name one
(``PUT /api/v1/datasets/{id}/schema`` with ``ontologyKey``): the key and the
account it was uploaded under. Extraction on the dataset uses it whenever the
call names no ontology of its own, whoever the caller is.

Precedence: the call's own choice (``ontology_key`` on the API; ``config`` or
``ontology_file_path`` in Python, including a config that turns the ontology
off) > the dataset's ontology > ``ONTOLOGY_FILE_PATH``.
"""

import asyncio
from types import SimpleNamespace
from uuid import UUID

from sqlalchemy import select

from cognee.modules.ontology.base_ontology_resolver import BaseOntologyResolver
from cognee.modules.ontology.ontology_config import Config
from cognee.shared.logging_utils import get_logger

logger = get_logger("dataset_ontology")

# Where a resolved ontology configuration came from: "call" when the caller
# named one or turned it off, "environment" when it is what the environment
# configures. Only the latter gives way to the dataset's ontology.
SOURCE_CALL = "call"
SOURCE_ENVIRONMENT = "environment"

# dataset id -> ((key, owner id, uploaded_at), resolver). A resolver parses its
# file once; a new upload under the same key, or another key, replaces it.
_resolvers: dict[UUID, tuple[tuple, BaseOntologyResolver]] = {}


def ontology_chosen_by_call(config: Config | None) -> bool:
    """Whether the call chose its ontology (or none) itself.

    A configuration built by ``resolved_ontology_config`` says so in ``source``.
    One built by hand, without ``source``, counts as the call's choice when it
    names a resolver.
    """
    ontology_config = (config or {}).get("ontology_config")
    if not isinstance(ontology_config, dict):
        return False
    source = ontology_config.get("source")
    if source is not None:
        return source == SOURCE_CALL
    return ontology_config.get("ontology_resolver") is not None


async def dataset_ontology_resolver(dataset_id: UUID) -> BaseOntologyResolver | None:
    """The resolver for the ontology the dataset names, or None.

    None when the dataset names no ontology, or names one its account has since
    deleted (logged; extraction then goes on without the dataset's ontology).
    """
    from cognee.api.v1.ontologies.ontologies import OntologyService
    from cognee.infrastructure.databases.relational import get_relational_engine
    from cognee.modules.data.models import DatasetConfiguration
    from cognee.modules.ontology.rdf_xml.RDFLibOntologyResolver import RDFLibOntologyResolver

    async with get_relational_engine().get_async_session() as session:
        row = (
            await session.execute(
                select(
                    DatasetConfiguration.ontology_key, DatasetConfiguration.ontology_owner_id
                ).where(DatasetConfiguration.dataset_id == dataset_id)
            )
        ).first()
    if row is None or not row.ontology_key or row.ontology_owner_id is None:
        _resolvers.pop(dataset_id, None)
        return None

    key, owner_id = row.ontology_key, row.ontology_owner_id
    service = OntologyService()
    owner = SimpleNamespace(id=owner_id)
    entry = (await service.list_ontologies(owner)).get(key)
    if entry is None:
        logger.warning(
            "Dataset %s names ontology %r of account %s, which no longer has it; "
            "extracting without the dataset's ontology.",
            dataset_id,
            key,
            owner_id,
        )
        _resolvers.pop(dataset_id, None)
        return None

    stamp = (key, str(owner_id), entry.get("uploaded_at"))
    cached = _resolvers.get(dataset_id)
    if cached is not None and cached[0] == stamp:
        return cached[1]

    files = await service.get_ontology_files([key], owner)
    # Parsing is CPU-bound: keep it off the event loop.
    resolver = await asyncio.to_thread(RDFLibOntologyResolver, ontology_file=files)
    _resolvers[dataset_id] = (stamp, resolver)
    return resolver
