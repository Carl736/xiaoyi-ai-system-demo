#定义Agent运行记录的数据模型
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


class AgentRunStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"


class AgentTaskStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    INCOMPLETE = "incomplete"
    BLOCKED = "blocked"


#一整个用户请求
class AgentRun(Base):
    """记录一次用户发起的 Agent 工作流。"""

    __tablename__ = "agent_run"

    run_id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
    )

    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("user.id"),
        nullable=False,
        index=True,
    )

    original_question: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    # JSON 字符串，例如：["教材UUID1", "教材UUID2"]
    document_ids_json: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="[]",
    )

    status: Mapped[AgentRunStatus] = mapped_column(
        SQLEnum(AgentRunStatus, name="agent_run_status"),
        nullable=False,
        default=AgentRunStatus.PENDING,
    )

    task_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
    )

    error_message: Mapped[Optional[str]] = mapped_column(
        Text,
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

#这次请求拆出的每项子任务
class AgentTaskRun(Base):
    """记录某次 Agent 工作流中的一项子任务。"""

    __tablename__ = "agent_task_run"

    # 两个字段一起作为主键：同一次运行里的 t1、t2 各有一条记录
    run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("agent_run.run_id", ondelete="CASCADE"),
        primary_key=True,
    )

    task_id: Mapped[str] = mapped_column(
        String(32),
        primary_key=True,
    )

    task_order: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    question: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    # JSON 字符串，例如：["t1", "t2"]；没有依赖时保存为 []
    depends_on_json: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="[]",
    )

    # JSON 字符串，例如：["textbook_search"]
    tool_hints_json: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="[]",
    )

    agent_role: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="general",
    )

    status: Mapped[AgentTaskStatus] = mapped_column(
        SQLEnum(AgentTaskStatus, name="agent_task_status"),
        nullable=False,
        default=AgentTaskStatus.PENDING,
    )

    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
    )

    # 完整保存 worker 返回的字典，包含 answer、tool_calls 等
    result_json: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )

    # 保存最近一次不完整结果，和 runner 里的 last_result 对应
    last_result_json: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )

    error_message: Mapped[Optional[str]] = mapped_column(
        Text,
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






























