from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Dict, Optional, Any, Union
from enum import Enum


class DeploymentStatus(str, Enum):
    SUCCESS = "success"
    FAILED = "failed"
    IN_PROGRESS = "in_progress"
    ROLLBACK = "rollback"


class CheckSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    BLOCKER = "blocker"


class RollbackStepType(str, Enum):
    DATABASE = "database"
    CONFIG = "config"
    IMAGE = "image"
    SERVICE = "service"
    TRAFFIC = "traffic"
    VERIFY = "verify"


class StepStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass
class DatabaseChange:
    script_name: str
    script_path: str
    version: str
    is_reversible: bool
    rollback_script_path: Optional[str] = None
    description: Optional[str] = None


@dataclass
class ImageInfo:
    repository: str
    name: str
    tag: str
    digest: Optional[str] = None
    build_time: Optional[datetime] = None

    @property
    def full_image(self) -> str:
        return f"{self.repository}/{self.name}:{self.tag}"


@dataclass
class ConfigVersion:
    version: str
    config_path: str
    environment: str
    items: Dict[str, Any] = field(default_factory=dict)
    change_summary: Optional[str] = None


@dataclass
class DeploymentRecord:
    deploy_id: str
    service_name: str
    environment: str
    deploy_time: datetime
    deployer: str
    status: DeploymentStatus
    image: ImageInfo
    config_version: ConfigVersion
    database_changes: List[DatabaseChange] = field(default_factory=list)
    change_summary: str = ""
    rollback_note: str = ""
    source_commit: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class CheckResult:
    name: str
    severity: CheckSeverity
    passed: bool
    message: str
    details: Optional[Dict[str, Any]] = None


@dataclass
class DependencyCheckReport:
    target_deploy_id: str
    checks: List[CheckResult] = field(default_factory=list)
    timestamp: datetime = field(default_factory=datetime.now)

    @property
    def has_blockers(self) -> bool:
        return any(c.severity == CheckSeverity.BLOCKER for c in self.checks)

    @property
    def has_errors(self) -> bool:
        return any(c.severity in (CheckSeverity.BLOCKER, CheckSeverity.ERROR) for c in self.checks)

    @property
    def has_warnings(self) -> bool:
        return any(c.severity == CheckSeverity.WARNING for c in self.checks)


@dataclass
class RollbackStep:
    step_id: str
    step_type: RollbackStepType
    title: str
    description: str
    command: str
    expected_result: str
    prerequisites: List[str] = field(default_factory=list)
    manual_verification_required: bool = False
    estimated_duration_minutes: int = 5
    status: StepStatus = StepStatus.PENDING
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    result: Optional[str] = None
    error_message: Optional[str] = None


@dataclass
class RollbackPlan:
    source_deploy_id: str
    target_deploy_id: str
    service_name: str
    environment: str
    steps: List[RollbackStep] = field(default_factory=list)
    created_at: datetime = field(default_factory=datetime.now)
    total_estimated_minutes: int = 0
    notes: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    def calculate_total_time(self) -> int:
        self.total_estimated_minutes = sum(s.estimated_duration_minutes for s in self.steps)
        return self.total_estimated_minutes


@dataclass
class DiffSummary:
    field: str
    source_value: Any
    target_value: Any
    change_type: str  # added, removed, modified, unchanged
    category: str  # image, config, database, metadata


@dataclass
class RollbackReport:
    plan: RollbackPlan
    check_report: DependencyCheckReport
    diff_summary: List[DiffSummary]
    source_deployment: DeploymentRecord
    target_deployment: DeploymentRecord
    execution_result: Optional["ExecutionResult"] = None
    generated_at: datetime = field(default_factory=datetime.now)


@dataclass
class ExecutionResult:
    plan_id: str
    steps_executed: List[RollbackStep] = field(default_factory=list)
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    success: bool = False
    overall_result: str = ""
    output_log: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
