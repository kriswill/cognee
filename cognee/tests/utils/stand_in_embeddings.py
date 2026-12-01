"""A stand-in embedding engine for unit tests that embed only on the way.

A test about sessions, permissions or pipelines often stores text, and storing
text embeds it. With no embedding settings and no LLM key that means the local
default model, which is downloaded on first use (perplexity-ai/pplx-embed-v1-0.6b,
about 700 MB): a fast unit test became a network download, and a stalled one hung
the run. The stand-in answers with deterministic vectors from a hash of each
text, so equal texts get equal vectors and nothing is loaded or fetched.

Use the ``stand_in_embeddings`` fixture in a test, or in a module's
``pytestmark = pytest.mark.usefixtures("stand_in_embeddings")``. Tests of the
real engines fake the model itself; no unit test loads one.
"""

import hashlib
import importlib
import math
import struct

import pytest

from cognee.infrastructure.databases.vector.embeddings.EmbeddingEngine import EmbeddingResult

GET_ENGINE_MODULE = "cognee.infrastructure.databases.vector.embeddings.get_embedding_engine"


class StandInTokenizer:
    """Whitespace tokens: enough for chunk sizing and token counts in unit tests."""

    def __init__(self, input_limit: int | None):
        self._input_limit = input_limit

    def extract_tokens(self, text: str) -> list[str]:
        return text.split()

    def count_tokens(self, text: str) -> int:
        return len(text.split())

    def model_input_limit(self) -> int | None:
        return self._input_limit

    def decode_single_token(self, token) -> str:
        return str(token)


class StandInEmbeddingEngine:
    """Deterministic unit vectors of the configured size; no model, no network."""

    def __init__(self, model: str, dimensions: int, input_limit: int | None = 512):
        self.model = model
        self.dimensions = dimensions
        self.batch_size = 32
        self.mock = True
        self._input_limit = input_limit
        self.tokenizer = StandInTokenizer(input_limit)

    def _vector(self, text: str) -> list[float]:
        values: list[float] = []
        counter = 0
        while len(values) < self.dimensions:
            digest = hashlib.sha256(f"{counter}:{text}".encode()).digest()
            values.extend((word / 0xFFFFFFFF) * 2 - 1 for word in struct.unpack(">8I", digest))
            counter += 1
        values = values[: self.dimensions]
        norm = math.sqrt(sum(v * v for v in values)) or 1.0
        return [v / norm for v in values]

    async def embed_text(self, text: list[str]) -> EmbeddingResult:
        return EmbeddingResult(
            [self._vector(item) for item in text],
            tokens=sum(len(item.split()) for item in text),
        )

    def get_vector_size(self) -> int:
        return self.dimensions

    def get_batch_size(self) -> int:
        return self.batch_size

    async def input_limit(self) -> int | None:
        return self._input_limit

    def get_tokenizer(self) -> StandInTokenizer:
        return self.tokenizer


@pytest.fixture
def stand_in_embeddings(monkeypatch):
    """Every embedding engine the code asks for is a stand-in of the size the
    configuration names. One engine per configuration, as the real factory's
    cache gives."""
    engines: dict[tuple, StandInEmbeddingEngine] = {}

    def create_embedding_engine(
        embedding_provider,
        embedding_model,
        embedding_dimensions,
        embedding_max_completion_tokens,
        *_args,
        **_kwargs,
    ):
        key = (embedding_provider, embedding_model, embedding_dimensions)
        if key not in engines:
            engines[key] = StandInEmbeddingEngine(
                model=embedding_model,
                dimensions=int(embedding_dimensions or 1024),
                input_limit=embedding_max_completion_tokens or 512,
            )
        return engines[key]

    # The package re-exports a function under the module's own name, so a dotted
    # path would land on the function: patch the module object.
    module = importlib.import_module(GET_ENGINE_MODULE)
    monkeypatch.setattr(module, "create_embedding_engine", create_embedding_engine)
    yield engines
