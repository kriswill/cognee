from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import Column, DateTime, ForeignKey, String, Text, Uuid
from sqlalchemy.orm import relationship
from sqlalchemy.types import JSON as GenericJSON

from cognee.infrastructure.databases.relational import Base


class DatasetConfiguration(Base):
    __tablename__ = "dataset_configurations"

    id = Column(Uuid, primary_key=True, default=uuid4)
    dataset_id = Column(
        Uuid, ForeignKey("datasets.id", ondelete="CASCADE"), unique=True, nullable=False
    )

    graph_schema = Column(GenericJSON, nullable=True)
    custom_prompt = Column(Text, nullable=True)
    # The ontology extraction on this dataset uses when a call names none: an
    # uploaded ontology's key and the account it was uploaded under (uploads
    # are stored per account). See cognee.modules.ontology.dataset_ontology.
    ontology_key = Column(String(128), nullable=True)
    ontology_owner_id = Column(Uuid, nullable=True)

    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime(timezone=True), onupdate=lambda: datetime.now(timezone.utc))

    dataset = relationship("Dataset", back_populates="configuration")
