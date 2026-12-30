#任务记录长什么样子
from datetime import datetime
import enum
from typing import Optional

from sqlalchemy import (
    DateTime,
    Enum as SQLEnum,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.database import Base


class IngestionJobStatus(str, enum.Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class DocumentIngestionJob(Base):
    """记录一次教材解析、OCR 和索引入库任务。"""

    __tablename__ = "document_ingestion_job"

    job_id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
    )

    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("user.id"),
        nullable=False,
        index=True,
    )

    filename: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    filepath: Mapped[str] = mapped_column(
        String(512),
        nullable=False,
    )

    document_id: Mapped[Optional[str]] = mapped_column(
        String(64),
        ForeignKey("document.document_id"),
        nullable=True,
    )

    status: Mapped[IngestionJobStatus] = mapped_column(
        SQLEnum(IngestionJobStatus, name="ingestion_job_status"),
        nullable=False,
        default=IngestionJobStatus.PENDING,
    )

    stage: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="queued",
    )

    error_message: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )

    total_pages: Mapped[Optional[int]] = mapped_column(
        Integer,
        nullable=True,
    )

    total_chunks: Mapped[Optional[int]] = mapped_column(
        Integer,
        nullable=True,
    )

    ocr_pages: Mapped[Optional[int]] = mapped_column(
        Integer,
        nullable=True,
    )

    visual_pages: Mapped[Optional[int]] = mapped_column(
        Integer,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )



















