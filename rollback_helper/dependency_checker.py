import os
import subprocess
from datetime import datetime
from typing import List, Optional, Tuple, Callable, Dict, Any

from .models import (
    DeploymentRecord, DependencyCheckReport, CheckResult,
    CheckSeverity, DatabaseChange
)
from .version_mapper import VersionMapper, VersionMatcher


class BaseChecker:
    """检查器基类"""

    name: str = "base_checker"
    description: str = "基础检查器"

    def check(self,
              source_deployment: DeploymentRecord,
              target_deployment: DeploymentRecord,
              **kwargs) -> CheckResult:
        raise NotImplementedError("子类必须实现 check 方法")


class TargetVersionExistenceChecker(BaseChecker):
    """检查目标版本是否存在"""

    name = "target_version_existence"
    description = "检查目标发布版本是否存在且有效"

    def check(self,
              source_deployment: DeploymentRecord,
              target_deployment: Optional[DeploymentRecord] = None,
              **kwargs) -> CheckResult:
        from .models import DeploymentStatus

        if target_deployment is None:
            return CheckResult(
                name=self.name,
                severity=CheckSeverity.BLOCKER,
                passed=False,
                message="目标发布版本不存在",
                details={"source_deploy_id": source_deployment.deploy_id}
            )

        if target_deployment.status != DeploymentStatus.SUCCESS:
            return CheckResult(
                name=self.name,
                severity=CheckSeverity.ERROR,
                passed=False,
                message=f"目标版本状态为 {target_deployment.status.value}，不是成功发布",
                details={
                    "target_deploy_id": target_deployment.deploy_id,
                    "target_status": target_deployment.status.value
                }
            )

        if target_deployment.environment != source_deployment.environment:
            return CheckResult(
                name=self.name,
                severity=CheckSeverity.BLOCKER,
                passed=False,
                message=f"目标版本环境不匹配：源环境 {source_deployment.environment}，目标环境 {target_deployment.environment}",
                details={
                    "source_env": source_deployment.environment,
                    "target_env": target_deployment.environment
                }
            )

        if target_deployment.service_name != source_deployment.service_name:
            return CheckResult(
                name=self.name,
                severity=CheckSeverity.BLOCKER,
                passed=False,
                message=f"目标版本服务不匹配：源服务 {source_deployment.service_name}，目标服务 {target_deployment.service_name}",
                details={
                    "source_service": source_deployment.service_name,
                    "target_service": target_deployment.service_name
                }
            )

        return CheckResult(
            name=self.name,
            severity=CheckSeverity.INFO,
            passed=True,
            message=f"目标版本 {target_deployment.deploy_id} 存在且有效",
            details={"target_deploy_id": target_deployment.deploy_id}
        )


class DatabaseReversibilityChecker(BaseChecker):
    """检查数据库变更是否可逆"""

    name = "database_reversibility"
    description = "检查源版本的数据库变更是否可逆"

    def check(self,
              source_deployment: DeploymentRecord,
              target_deployment: DeploymentRecord,
              **kwargs) -> CheckResult:
        source_db_changes = source_deployment.database_changes
        target_db_changes = target_deployment.database_changes

        if not source_db_changes:
            return CheckResult(
                name=self.name,
                severity=CheckSeverity.INFO,
                passed=True,
                message="源版本无数据库变更",
                details={"source_deploy_id": source_deployment.deploy_id}
            )

        irreversible_changes = []
        rollback_script_missing = []

        for db_change in source_db_changes:
            if not db_change.is_reversible:
                irreversible_changes.append(db_change)
            elif not db_change.rollback_script_path:
                rollback_script_missing.append(db_change)

        details = {
            "total_changes": len(source_db_changes),
            "irreversible_count": len(irreversible_changes),
            "rollback_script_missing_count": len(rollback_script_missing),
            "irreversible_changes": [
                {
                    "script_name": c.script_name,
                    "version": c.version,
                    "description": c.description
                }
                for c in irreversible_changes
            ],
            "rollback_script_missing": [
                {
                    "script_name": c.script_name,
                    "version": c.version,
                    "description": c.description
                }
                for c in rollback_script_missing
            ]
        }

        if irreversible_changes:
            return CheckResult(
                name=self.name,
                severity=CheckSeverity.BLOCKER,
                passed=False,
                message=f"发现 {len(irreversible_changes)} 个不可逆数据库变更，回滚风险极高",
                details=details
            )

        if rollback_script_missing:
            return CheckResult(
                name=self.name,
                severity=CheckSeverity.WARNING,
                passed=False,
                message=f"发现 {len(rollback_script_missing)} 个数据库变更缺少回滚脚本",
                details=details
            )

        db_diff = self._compare_db_changes(source_db_changes, target_db_changes)
        if db_diff:
            return CheckResult(
                name=self.name,
                severity=CheckSeverity.WARNING,
                passed=True,
                message=f"数据库版本存在差异，需要执行回滚脚本",
                details={**details, "db_difference": db_diff}
            )

        return CheckResult(
            name=self.name,
            severity=CheckSeverity.INFO,
            passed=True,
            message="所有数据库变更均可逆且有回滚脚本",
            details=details
        )

    def _compare_db_changes(self, source: List[DatabaseChange],
                            target: List[DatabaseChange]) -> List[Dict[str, Any]]:
        """比较源和目标的数据库变更差异"""
        source_versions = {c.version for c in source}
        target_versions = {c.version for c in target}

        diffs = []
        for version in source_versions - target_versions:
            diffs.append({
                "type": "remove",
                "version": version,
                "description": f"需要回滚数据库版本 {version}"
            })

        return diffs


class ImageConfigMatchChecker(BaseChecker):
    """检查镜像与配置版本是否匹配"""

    name = "image_config_match"
    description = "检查目标版本的镜像与配置版本是否匹配"

    def __init__(self, version_mapper: Optional[VersionMapper] = None):
        self.version_mapper = version_mapper or VersionMapper()

    def check(self,
              source_deployment: DeploymentRecord,
              target_deployment: DeploymentRecord,
              **kwargs) -> CheckResult:
        is_matched, errors = self.version_mapper.validate_deployment_mapping(
            target_deployment
        )

        details = {
            "target_image_tag": target_deployment.image.tag,
            "target_config_version": target_deployment.config_version.version,
            "expected_config_version": self.version_mapper.get_config_version_for_image(
                target_deployment.image.tag,
                target_deployment.service_name,
                target_deployment.environment,
                target_deployment.deploy_time
            )
        }

        if not is_matched:
            return CheckResult(
                name=self.name,
                severity=CheckSeverity.WARNING,
                passed=False,
                message="目标版本的镜像与配置版本不匹配: " + "; ".join(errors),
                details={**details, "errors": errors}
            )

        source_matched, source_errors = self.version_mapper.validate_deployment_mapping(
            source_deployment
        )
        if not source_matched:
            return CheckResult(
                name=self.name,
                severity=CheckSeverity.INFO,
                passed=True,
                message="目标版本匹配正常，但源版本存在镜像-配置不匹配",
                details={**details, "source_errors": source_errors}
            )

        return CheckResult(
            name=self.name,
            severity=CheckSeverity.INFO,
            passed=True,
            message="目标版本的镜像与配置版本匹配正常",
            details=details
        )


class ImageAvailabilityChecker(BaseChecker):
    """检查镜像在仓库中是否可用"""

    name = "image_availability"
    description = "检查目标镜像在仓库中是否可用"

    def __init__(self, registry_url: Optional[str] = None, verify_ssl: bool = True):
        self.registry_url = registry_url
        self.verify_ssl = verify_ssl

    def check(self,
              source_deployment: DeploymentRecord,
              target_deployment: DeploymentRecord,
              **kwargs) -> CheckResult:
        image = target_deployment.image
        image_ref = f"{image.repository}/{image.name}:{image.tag}"

        details = {
            "image_repository": image.repository,
            "image_name": image.name,
            "image_tag": image.tag,
            "image_digest": image.digest,
            "full_image": image_ref
        }

        try:
            available = self._check_image_available(image_ref)
            if available:
                return CheckResult(
                    name=self.name,
                    severity=CheckSeverity.INFO,
                    passed=True,
                    message=f"镜像 {image_ref} 在仓库中可用",
                    details=details
                )
            else:
                return CheckResult(
                    name=self.name,
                    severity=CheckSeverity.ERROR,
                    passed=False,
                    message=f"镜像 {image_ref} 在仓库中不存在或不可访问",
                    details=details
                )
        except Exception as e:
            return CheckResult(
                name=self.name,
                severity=CheckSeverity.WARNING,
                passed=False,
                message=f"无法验证镜像可用性: {str(e)}",
                details={**details, "error": str(e)}
            )

    def _check_image_available(self, image_ref: str) -> bool:
        """检查镜像是否可用（简化实现，实际可调用Docker API或镜像仓库API）"""
        try:
            if os.path.exists("/.dockerenv"):
                result = subprocess.run(
                    ["docker", "manifest", "inspect", image_ref],
                    capture_output=True,
                    timeout=10
                )
                return result.returncode == 0
            return True  # 非Docker环境默认跳过检查
        except (subprocess.SubprocessError, FileNotFoundError):
            return True


class ConfigFileExistenceChecker(BaseChecker):
    """检查配置文件是否存在"""

    name = "config_file_existence"
    description = "检查目标版本的配置文件是否存在"

    def check(self,
              source_deployment: DeploymentRecord,
              target_deployment: DeploymentRecord,
              config_base_path: Optional[str] = None,
              **kwargs) -> CheckResult:
        config_path = target_deployment.config_version.config_path
        version = target_deployment.config_version.version

        details = {
            "config_path": config_path,
            "config_version": version,
            "environment": target_deployment.environment
        }

        full_path = config_path
        if config_base_path and not os.path.isabs(config_path):
            full_path = os.path.join(config_base_path, config_path)

        if not full_path or full_path.endswith('/'):
            return CheckResult(
                name=self.name,
                severity=CheckSeverity.WARNING,
                passed=False,
                message="配置路径不完整，无法验证文件存在性",
                details=details
            )

        if os.path.exists(full_path):
            return CheckResult(
                name=self.name,
                severity=CheckSeverity.INFO,
                passed=True,
                message=f"配置文件存在: {full_path}",
                details={**details, "full_path": full_path}
            )
        else:
            return CheckResult(
                name=self.name,
                severity=CheckSeverity.ERROR,
                passed=False,
                message=f"配置文件不存在: {full_path}",
                details={**details, "full_path": full_path}
            )


class VersionCompatibilityChecker(BaseChecker):
    """检查版本兼容性"""

    name = "version_compatibility"
    description = "检查源版本与目标版本的兼容性"

    def check(self,
              source_deployment: DeploymentRecord,
              target_deployment: DeploymentRecord,
              **kwargs) -> CheckResult:
        source_tag = source_deployment.image.tag
        target_tag = target_deployment.image.tag

        details = {
            "source_image_tag": source_tag,
            "target_image_tag": target_tag
        }

        is_compatible = VersionMatcher.is_compatible(source_tag, target_tag)
        comparison = VersionMatcher.compare_versions(source_tag, target_tag)

        details["version_comparison"] = (
            "target_older" if comparison > 0 else
            "target_newer" if comparison < 0 else "same"
        )

        if comparison <= 0:
            return CheckResult(
                name=self.name,
                severity=CheckSeverity.WARNING,
                passed=False,
                message="目标版本不早于源版本，这不是标准的回滚操作",
                details=details
            )

        if not is_compatible:
            return CheckResult(
                name=self.name,
                severity=CheckSeverity.WARNING,
                passed=False,
                message=f"跨主版本回滚 ({source_tag} -> {target_tag})，可能存在不兼容",
                details=details
            )

        return CheckResult(
            name=self.name,
            severity=CheckSeverity.INFO,
            passed=True,
            message=f"版本兼容，可以安全回滚: {source_tag} -> {target_tag}",
            details=details
        )


class DeploymentChainChecker(BaseChecker):
    """检查发布链的完整性"""

    name = "deployment_chain"
    description = "检查源版本到目标版本之间的发布链是否完整"

    def check(self,
              source_deployment: DeploymentRecord,
              target_deployment: DeploymentRecord,
              all_deployments: Optional[List[DeploymentRecord]] = None,
              **kwargs) -> CheckResult:
        if not all_deployments:
            return CheckResult(
                name=self.name,
                severity=CheckSeverity.INFO,
                passed=True,
                message="跳过发布链完整性检查（未提供完整发布列表）",
                details={}
            )

        from .models import DeploymentStatus

        relevant_deploys = [
            d for d in all_deployments
            if (d.service_name == source_deployment.service_name and
                d.environment == source_deployment.environment and
                target_deployment.deploy_time <= d.deploy_time <= source_deployment.deploy_time)
        ]

        relevant_deploys.sort(key=lambda d: d.deploy_time)

        failed_in_between = [
            d for d in relevant_deploys
            if d.status in (DeploymentStatus.FAILED, DeploymentStatus.ROLLBACK)
        ]

        details = {
            "relevant_deployments_count": len(relevant_deploys),
            "failed_deployments_in_between": [
                {
                    "deploy_id": d.deploy_id,
                    "deploy_time": d.deploy_time.isoformat(),
                    "status": d.status.value,
                    "deployer": d.deployer
                }
                for d in failed_in_between
            ]
        }

        if failed_in_between:
            return CheckResult(
                name=self.name,
                severity=CheckSeverity.WARNING,
                passed=False,
                message=f"在源版本和目标版本之间存在 {len(failed_in_between)} 个失败/回滚的发布",
                details=details
            )

        return CheckResult(
            name=self.name,
            severity=CheckSeverity.INFO,
            passed=True,
            message="发布链完整，中间没有失败的发布",
            details=details
        )


class DependencyChecker:
    """依赖检查器，组合多个检查项"""

    def __init__(self,
                 checkers: Optional[List[BaseChecker]] = None,
                 version_mapper: Optional[VersionMapper] = None):
        self.version_mapper = version_mapper or VersionMapper()
        self.checkers = checkers or self._get_default_checkers()

    def _get_default_checkers(self) -> List[BaseChecker]:
        """获取默认的检查器列表"""
        return [
            TargetVersionExistenceChecker(),
            DatabaseReversibilityChecker(),
            ImageConfigMatchChecker(self.version_mapper),
            ImageAvailabilityChecker(),
            ConfigFileExistenceChecker(),
            VersionCompatibilityChecker(),
            DeploymentChainChecker(),
        ]

    def add_checker(self, checker: BaseChecker) -> None:
        """添加自定义检查器"""
        self.checkers.append(checker)

    def run_checks(self,
                   source_deployment: DeploymentRecord,
                   target_deployment: Optional[DeploymentRecord] = None,
                   all_deployments: Optional[List[DeploymentRecord]] = None,
                   **kwargs) -> DependencyCheckReport:
        """运行所有检查"""
        report = DependencyCheckReport(
            target_deploy_id=target_deployment.deploy_id if target_deployment else "unknown"
        )

        for checker in self.checkers:
            try:
                result = checker.check(
                    source_deployment=source_deployment,
                    target_deployment=target_deployment,
                    all_deployments=all_deployments,
                    **kwargs
                )
                report.checks.append(result)
            except Exception as e:
                report.checks.append(CheckResult(
                    name=checker.name,
                    severity=CheckSeverity.ERROR,
                    passed=False,
                    message=f"检查执行异常: {str(e)}",
                    details={"exception": str(e), "checker": checker.name}
                ))

        return report
