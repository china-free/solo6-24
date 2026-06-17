import uuid
from datetime import datetime
from typing import List, Optional, Dict, Any, Tuple

from .models import (
    DeploymentRecord, RollbackPlan, RollbackStep, RollbackStepType,
    StepStatus, DiffSummary, DependencyCheckReport, CheckSeverity
)
from .dependency_checker import DependencyChecker


class RollbackPlanner:
    """回滚计划生成器"""

    def __init__(self, dependency_checker: Optional[DependencyChecker] = None):
        self.dependency_checker = dependency_checker or DependencyChecker()

    def generate_plan(self,
                      source_deployment: DeploymentRecord,
                      target_deployment: DeploymentRecord,
                      all_deployments: Optional[List[DeploymentRecord]] = None,
                      auto_precheck: bool = True,
                      **kwargs) -> Tuple[RollbackPlan, DependencyCheckReport, List[DiffSummary]]:
        """生成完整的回滚计划"""
        if auto_precheck:
            check_report = self.dependency_checker.run_checks(
                source_deployment=source_deployment,
                target_deployment=target_deployment,
                all_deployments=all_deployments,
                **kwargs
            )
        else:
            check_report = DependencyCheckReport(
                target_deploy_id=target_deployment.deploy_id
            )

        diff_summary = self._generate_diff_summary(
            source_deployment, target_deployment
        )

        plan = RollbackPlan(
            source_deploy_id=source_deployment.deploy_id,
            target_deploy_id=target_deployment.deploy_id,
            service_name=target_deployment.service_name,
            environment=target_deployment.environment,
            created_at=datetime.now()
        )

        steps = []
        step_index = 1

        steps.append(self._create_preparation_step(step_index, source_deployment, target_deployment))
        step_index += 1

        if source_deployment.database_changes:
            db_steps = self._create_database_steps(
                step_index, source_deployment, target_deployment
            )
            steps.extend(db_steps)
            step_index += len(db_steps)

        traffic_step = self._create_traffic_drain_step(step_index, source_deployment)
        steps.append(traffic_step)
        step_index += 1

        config_step = self._create_config_rollback_step(
            step_index, source_deployment, target_deployment
        )
        steps.append(config_step)
        step_index += 1

        image_step = self._create_image_rollback_step(
            step_index, source_deployment, target_deployment
        )
        steps.append(image_step)
        step_index += 1

        service_step = self._create_service_restart_step(
            step_index, target_deployment
        )
        steps.append(service_step)
        step_index += 1

        traffic_restore_step = self._create_traffic_restore_step(
            step_index, target_deployment
        )
        steps.append(traffic_restore_step)
        step_index += 1

        verify_step = self._create_verification_step(
            step_index, source_deployment, target_deployment
        )
        steps.append(verify_step)

        plan.steps = steps
        plan.calculate_total_time()

        self._add_plan_notes(plan, source_deployment, target_deployment, check_report)
        self._add_plan_warnings(plan, check_report, diff_summary)

        return plan, check_report, diff_summary

    def _generate_diff_summary(self,
                               source: DeploymentRecord,
                               target: DeploymentRecord) -> List[DiffSummary]:
        """生成源版本与目标版本的差异摘要"""
        diffs = []

        source_image = source.image
        target_image = target.image

        for field in ['repository', 'name', 'tag', 'digest']:
            source_val = getattr(source_image, field)
            target_val = getattr(target_image, field)
            change_type = self._get_change_type(source_val, target_val)
            if change_type != 'unchanged':
                diffs.append(DiffSummary(
                    field=f"image.{field}",
                    source_value=source_val,
                    target_value=target_val,
                    change_type=change_type,
                    category="image"
                ))

        source_config = source.config_version
        target_config = target.config_version

        for field in ['version', 'config_path', 'environment']:
            source_val = getattr(source_config, field)
            target_val = getattr(target_config, field)
            change_type = self._get_change_type(source_val, target_val)
            if change_type != 'unchanged':
                diffs.append(DiffSummary(
                    field=f"config.{field}",
                    source_value=source_val,
                    target_value=target_val,
                    change_type=change_type,
                    category="config"
                ))

        source_db_versions = {c.version for c in source.database_changes}
        target_db_versions = {c.version for c in target.database_changes}

        for version in source_db_versions - target_db_versions:
            db_change = next(c for c in source.database_changes if c.version == version)
            diffs.append(DiffSummary(
                field=f"database.{version}",
                source_value=db_change.script_name,
                target_value=None,
                change_type="removed",
                category="database"
            ))

        for field in ['change_summary', 'rollback_note', 'source_commit']:
            source_val = getattr(source, field)
            target_val = getattr(target, field)
            change_type = self._get_change_type(source_val, target_val)
            if change_type != 'unchanged':
                diffs.append(DiffSummary(
                    field=field,
                    source_value=source_val,
                    target_value=target_val,
                    change_type=change_type,
                    category="metadata"
                ))

        return diffs

    def _get_change_type(self, source_val: Any, target_val: Any) -> str:
        """判断变更类型"""
        if source_val == target_val:
            return "unchanged"
        if source_val is None and target_val is not None:
            return "added"
        if source_val is not None and target_val is None:
            return "removed"
        return "modified"

    def _create_step_id(self, prefix: str, index: int) -> str:
        """生成步骤ID"""
        return f"{prefix}-{index:03d}-{uuid.uuid4().hex[:8]}"

    def _create_preparation_step(self,
                                 index: int,
                                 source: DeploymentRecord,
                                 target: DeploymentRecord) -> RollbackStep:
        """创建回滚准备步骤"""
        return RollbackStep(
            step_id=self._create_step_id("prep", index),
            step_type=RollbackStepType.VERIFY,
            title="回滚前准备",
            description=f"确认回滚参数：从版本 {source.deploy_id} ({source.image.tag}) 回滚到 {target.deploy_id} ({target.image.tag})",
            command="echo '确认回滚操作已获授权，相关人员已通知'",
            expected_result="回滚操作已确认，准备工作完成",
            prerequisites=[
                "回滚操作已获得授权",
                "相关开发和运维人员已通知",
                "监控系统已关注"
            ],
            manual_verification_required=True,
            estimated_duration_minutes=3
        )

    def _create_database_steps(self,
                               start_index: int,
                               source: DeploymentRecord,
                               target: DeploymentRecord) -> List[RollbackStep]:
        """创建数据库回滚步骤"""
        steps = []
        source_db_versions = {c.version: c for c in source.database_changes}
        target_db_versions = {c.version for c in target.database_changes}

        versions_to_rollback = [
            v for v in source_db_versions
            if v not in target_db_versions
        ]
        versions_to_rollback.sort(reverse=True)

        for i, version in enumerate(versions_to_rollback):
            db_change = source_db_versions[version]
            step_index = start_index + i

            if db_change.rollback_script_path:
                command = f"mysql -u user -p < {db_change.rollback_script_path}"
            else:
                command = f"# 手动回滚: {db_change.description or db_change.script_name}"

            step = RollbackStep(
                step_id=self._create_step_id("db", step_index),
                step_type=RollbackStepType.DATABASE,
                title=f"回滚数据库变更 {version}",
                description=f"回滚脚本: {db_change.script_name}\n说明: {db_change.description or '无详细说明'}",
                command=command,
                expected_result=f"数据库版本 {version} 已成功回滚",
                prerequisites=[
                    "数据库备份已完成",
                    "回滚脚本已验证"
                ],
                manual_verification_required=not db_change.is_reversible,
                estimated_duration_minutes=10
            )
            steps.append(step)

        return steps

    def _create_traffic_drain_step(self,
                                   index: int,
                                   source: DeploymentRecord) -> RollbackStep:
        """创建流量摘除步骤"""
        return RollbackStep(
            step_id=self._create_step_id("traffic", index),
            title="摘除服务流量",
            step_type=RollbackStepType.TRAFFIC,
            description=f"将 {source.service_name} 服务从负载均衡中摘除，等待现有请求处理完成",
            command=f"kubectl -n {source.environment} set deployment {source.service_name} replicas=0",
            expected_result="服务实例已停止，流量已完全摘除",
            prerequisites=[
                "确认没有关键业务在运行",
                "监控系统已确认流量下降"
            ],
            manual_verification_required=False,
            estimated_duration_minutes=5
        )

    def _create_config_rollback_step(self,
                                     index: int,
                                     source: DeploymentRecord,
                                     target: DeploymentRecord) -> RollbackStep:
        """创建配置回滚步骤"""
        source_config = source.config_version
        target_config = target.config_version

        return RollbackStep(
            step_id=self._create_step_id("config", index),
            step_type=RollbackStepType.CONFIG,
            title="回滚配置版本",
            description=f"从配置版本 {source_config.version} 回滚到 {target_config.version}",
            command=f"kubectl -n {target.environment} apply -f {target_config.config_path}",
            expected_result=f"配置已更新到版本 {target_config.version}",
            prerequisites=[
                f"目标配置文件 {target_config.config_path} 存在",
                "配置语法已验证"
            ],
            manual_verification_required=True,
            estimated_duration_minutes=3
        )

    def _create_image_rollback_step(self,
                                    index: int,
                                    source: DeploymentRecord,
                                    target: DeploymentRecord) -> RollbackStep:
        """创建镜像回滚步骤"""
        source_image = source.image
        target_image = target.image

        return RollbackStep(
            step_id=self._create_step_id("image", index),
            step_type=RollbackStepType.IMAGE,
            title="回滚镜像版本",
            description=f"从镜像 {source_image.tag} 回滚到 {target_image.tag}",
            command=(f"kubectl -n {target.environment} set image "
                     f"deployment/{target.service_name} "
                     f"{target.service_name}={target_image.full_image}"),
            expected_result=f"Deployment 镜像已更新为 {target_image.full_image}",
            prerequisites=[
                f"镜像 {target_image.full_image} 在仓库中可用",
                "镜像拉取测试已通过"
            ],
            manual_verification_required=False,
            estimated_duration_minutes=5
        )

    def _create_service_restart_step(self,
                                     index: int,
                                     target: DeploymentRecord) -> RollbackStep:
        """创建服务重启/恢复步骤"""
        return RollbackStep(
            step_id=self._create_step_id("service", index),
            step_type=RollbackStepType.SERVICE,
            title="恢复服务实例",
            description=f"重新启动 {target.service_name} 服务实例",
            command=f"kubectl -n {target.environment} set deployment {target.service_name} replicas=3",
            expected_result="服务实例已恢复到预期数量，Pod状态正常",
            prerequisites=[
                "配置和镜像更新已完成",
                "依赖服务状态正常"
            ],
            manual_verification_required=False,
            estimated_duration_minutes=5
        )

    def _create_traffic_restore_step(self,
                                     index: int,
                                     target: DeploymentRecord) -> RollbackStep:
        """创建流量恢复步骤"""
        return RollbackStep(
            step_id=self._create_step_id("traffic", index),
            step_type=RollbackStepType.TRAFFIC,
            title="恢复服务流量",
            description=f"将 {target.service_name} 服务重新加入负载均衡",
            command=f"kubectl -n {target.environment} rollout status deployment/{target.service_name} --watch",
            expected_result="服务已成功加入负载均衡，流量逐步恢复",
            prerequisites=[
                "服务实例健康检查通过",
                "应用日志无异常"
            ],
            manual_verification_required=True,
            estimated_duration_minutes=5
        )

    def _create_verification_step(self,
                                  index: int,
                                  source: DeploymentRecord,
                                  target: DeploymentRecord) -> RollbackStep:
        """创建验证步骤"""
        return RollbackStep(
            step_id=self._create_step_id("verify", index),
            step_type=RollbackStepType.VERIFY,
            title="回滚结果验证",
            description=f"验证从 {source.deploy_id} 回滚到 {target.deploy_id} 的结果",
            command=(f"kubectl -n {target.environment} get pods -l app={target.service_name} -o wide ; "
                     f"curl -s http://{target.service_name}.{target.environment}.svc/health | python -m json.tool"),
            expected_result="所有Pod状态正常，健康检查通过，业务接口返回预期结果",
            prerequisites=[
                "流量已完全恢复",
                "监控指标正常"
            ],
            manual_verification_required=True,
            estimated_duration_minutes=10
        )

    def _add_plan_notes(self,
                        plan: RollbackPlan,
                        source: DeploymentRecord,
                        target: DeploymentRecord,
                        check_report: DependencyCheckReport) -> None:
        """添加计划备注"""
        notes = []

        notes.append(f"源版本: {source.deploy_id} (镜像: {source.image.tag}, 配置: {source.config_version.version})")
        notes.append(f"目标版本: {target.deploy_id} (镜像: {target.image.tag}, 配置: {target.config_version.version})")
        notes.append(f"服务: {plan.service_name}, 环境: {plan.environment}")
        notes.append(f"发布人: {source.deployer}, 发布时间: {source.deploy_time}")

        if source.change_summary:
            notes.append(f"源版本变更摘要: {source.change_summary}")

        if source.rollback_note:
            notes.append(f"源版本回滚说明: {source.rollback_note}")

        if target.change_summary:
            notes.append(f"目标版本变更摘要: {target.change_summary}")

        if check_report.has_warnings:
            warning_count = sum(1 for c in check_report.checks if c.severity == CheckSeverity.WARNING)
            notes.append(f"注意: 存在 {warning_count} 个警告，请详细查看检查报告")

        plan.notes = notes

    def _add_plan_warnings(self,
                           plan: RollbackPlan,
                           check_report: DependencyCheckReport,
                           diff_summary: List[DiffSummary]) -> None:
        """添加计划警告"""
        warnings = []

        if check_report.has_blockers:
            blockers = [c for c in check_report.checks if c.severity == CheckSeverity.BLOCKER]
            for blocker in blockers:
                warnings.append(f"[严重] {blocker.message}")

        if check_report.has_errors:
            errors = [c for c in check_report.checks
                      if c.severity == CheckSeverity.ERROR and not c.passed]
            for error in errors:
                warnings.append(f"[错误] {error.message}")

        db_diffs = [d for d in diff_summary if d.category == "database"]
        if db_diffs:
            warnings.append(f"数据库变更回滚涉及 {len(db_diffs)} 个版本，请仔细核对回滚脚本")

        irreversible_dbs = [d for d in db_diffs if d.source_value]
        if irreversible_dbs:
            warnings.append("包含需要手动回滚的数据库变更，需要DBA介入确认")

        plan.warnings = warnings

    def generate_rollback_commands(self, plan: RollbackPlan) -> str:
        """生成纯命令列表，用于快速复制执行"""
        commands = []
        for i, step in enumerate(plan.steps, 1):
            commands.append(f"# Step {i:02d}: {step.title}")
            commands.append(f"# 预计耗时: {step.estimated_duration_minutes} 分钟")
            if step.manual_verification_required:
                commands.append("# ⚠️  需要手动验证")
            if step.prerequisites:
                commands.append("# 前置条件:")
                for p in step.prerequisites:
                    commands.append(f"#   - {p}")
            commands.append(step.command)
            commands.append("")
        return "\n".join(commands)
