import sys
import os
from datetime import datetime
from typing import Optional

import click
from rich.console import Console
from rich.panel import Panel

from . import __version__
from .models import (
    DeploymentRecord, DeploymentStatus, RollbackReport,
    DependencyCheckReport
)
from .deploy_loader import DeploymentLoader, DeploymentQuery
from .version_mapper import VersionMapper, VersionMatcher
from .dependency_checker import DependencyChecker
from .rollback_planner import RollbackPlanner
from .report_generator import ConsoleRenderer, ReportExporter
from .execution_tracker import ExecutionTracker, StepExecutor

console = Console()


class RollbackHelperContext:
    """CLI 上下文对象"""

    def __init__(self):
        self.data_source: Optional[str] = None
        self.mapping_file: Optional[str] = None
        self.storage_path: str = "rollback_history"
        self.loader: Optional[DeploymentLoader] = None
        self.query: Optional[DeploymentQuery] = None
        self.version_mapper: Optional[VersionMapper] = None
        self.dependency_checker: Optional[DependencyChecker] = None
        self.rollback_planner: Optional[RollbackPlanner] = None
        self.console_renderer: Optional[ConsoleRenderer] = None
        self.report_exporter: Optional[ReportExporter] = None
        self.execution_tracker: Optional[ExecutionTracker] = None

    def init(self):
        """初始化所有组件"""
        if not self.data_source:
            raise click.UsageError("请指定发布记录数据源 (--data-source)")

        self.loader = DeploymentLoader(self.data_source)
        records = self.loader.load()

        if not records:
            raise click.UsageError("未找到任何发布记录")

        self.query = DeploymentQuery(records)
        self.version_mapper = VersionMapper(self.mapping_file)
        self.version_mapper.build_mappings_from_deployments(records)
        self.dependency_checker = DependencyChecker(version_mapper=self.version_mapper)
        self.rollback_planner = RollbackPlanner(dependency_checker=self.dependency_checker)
        self.console_renderer = ConsoleRenderer()
        self.report_exporter = ReportExporter()
        self.execution_tracker = ExecutionTracker(self.storage_path)


pass_context = click.make_pass_decorator(RollbackHelperContext, ensure=True)


@click.group()
@click.version_option(__version__, prog_name="rollback-helper")
@click.option('--data-source', '-d', required=True,
              help='发布记录数据源 (JSON/YAML文件、目录或API地址)')
@click.option('--mapping-file', '-m', default=None,
              help='镜像-配置版本映射文件')
@click.option('--storage-path', '-s', default='rollback_history',
              help='执行历史存储路径')
@click.option('--verbose', '-v', is_flag=True, help='显示详细输出')
@pass_context
def cli(ctx: RollbackHelperContext, data_source: str, mapping_file: Optional[str],
        storage_path: str, verbose: bool):
    """发布回滚助手 - 帮助你快速定位发布、生成回滚计划、执行回滚操作"""
    ctx.data_source = data_source
    ctx.mapping_file = mapping_file
    ctx.storage_path = storage_path
    ctx.verbose = verbose

    if verbose:
        console.print(f"[dim]数据源: {data_source}[/dim]")
        console.print(f"[dim]存储路径: {storage_path}[/dim]")


@cli.command()
@click.option('--service', '-s', default=None, help='按服务名筛选')
@click.option('--environment', '-e', default=None, help='按环境筛选')
@click.option('--status', default=None,
              type=click.Choice(['success', 'failed', 'in_progress', 'rollback']),
              help='按状态筛选')
@click.option('--limit', '-n', default=20, help='显示最近N条记录')
@pass_context
def list(ctx: RollbackHelperContext, service: Optional[str], environment: Optional[str],
         status: Optional[str], limit: int):
    """列出发布记录"""
    ctx.init()

    records = ctx.query.list_all()

    if service:
        records = [r for r in records if r.service_name == service]
    if environment:
        records = [r for r in records if r.environment == environment]
    if status:
        records = [r for r in records if r.status.value == status]

    records = records[:limit]

    if not records:
        console.print("[yellow]未找到匹配的发布记录[/yellow]")
        return

    from rich.table import Table
    table = Table(title=f"📦 发布记录 (共 {len(records)} 条)", show_lines=True)
    table.add_column("发布ID", style="cyan", no_wrap=True)
    table.add_column("服务", style="green")
    table.add_column("环境", style="blue")
    table.add_column("发布时间", justify="center")
    table.add_column("发布人", style="yellow")
    table.add_column("状态", justify="center")
    table.add_column("镜像标签", style="magenta")
    table.add_column("配置版本", style="magenta")

    for record in records:
        status_color = {
            'success': 'green',
            'failed': 'red',
            'in_progress': 'yellow',
            'rollback': 'blue'
        }.get(record.status.value, 'white')

        status_icon = {
            'success': '✅',
            'failed': '❌',
            'in_progress': '⏳',
            'rollback': '↩️'
        }.get(record.status.value, '❓')

        table.add_row(
            record.deploy_id,
            record.service_name,
            record.environment,
            record.deploy_time.strftime('%Y-%m-%d %H:%M'),
            record.deployer,
            f"[{status_color}]{status_icon} {record.status.value}[/{status_color}]",
            record.image.tag,
            record.config_version.version
        )

    console.print(table)


@cli.command()
@click.argument('deploy_id')
@pass_context
def show(ctx: RollbackHelperContext, deploy_id: str):
    """显示指定发布的详细信息"""
    ctx.init()

    record = ctx.query.get_by_id(deploy_id)
    if not record:
        console.print(f"[red]✗ 未找到发布记录: {deploy_id}[/red]")
        sys.exit(1)

    ctx.console_renderer.print_deployment_info(record, f"发布详情 - {deploy_id}")

    if ctx.verbose and record.database_changes:
        from rich.table import Table
        table = Table(title="🗄️ 数据库变更", show_lines=True)
        table.add_column("版本", style="cyan")
        table.add_column("脚本名称", style="green")
        table.add_column("可逆", justify="center")
        table.add_column("回滚脚本")
        table.add_column("说明")

        for db in record.database_changes:
            reversible = "✅" if db.is_reversible else "❌"
            rollback = db.rollback_script_path or "无"
            table.add_row(
                db.version,
                db.script_name,
                reversible,
                rollback,
                db.description or "-"
            )
        console.print(table)


@cli.command()
@click.argument('source_deploy_id')
@click.option('--target', '-t', default=None, help='目标发布ID (默认是上一个成功发布)')
@click.option('--auto', '-a', is_flag=True, help='自动回滚到上一个成功发布')
@click.option('--list-candidates', '-l', is_flag=True, help='列出可用的回滚候选版本')
@pass_context
def plan(ctx: RollbackHelperContext, source_deploy_id: str, target: Optional[str],
         auto: bool, list_candidates: bool):
    """生成回滚计划"""
    ctx.init()

    source = ctx.query.get_by_id(source_deploy_id)
    if not source:
        console.print(f"[red]✗ 未找到源发布记录: {source_deploy_id}[/red]")
        sys.exit(1)

    if list_candidates:
        candidates = ctx.query.get_rollback_candidates(source_deploy_id)
        if not candidates:
            console.print("[yellow]没有找到可用的回滚候选版本[/yellow]")
            return

        from rich.table import Table
        table = Table(title=f"🎯 回滚候选版本 (源版本: {source_deploy_id})", show_lines=True)
        table.add_column("#", justify="right", width=4)
        table.add_column("发布ID", style="cyan")
        table.add_column("发布时间", justify="center")
        table.add_column("发布人")
        table.add_column("镜像标签", style="magenta")
        table.add_column("配置版本", style="magenta")
        table.add_column("变更摘要")

        for i, cand in enumerate(candidates, 1):
            table.add_row(
                str(i),
                cand.deploy_id,
                cand.deploy_time.strftime('%Y-%m-%d %H:%M'),
                cand.deployer,
                cand.image.tag,
                cand.config_version.version,
                cand.change_summary or "-"
            )
        console.print(table)
        return

    if auto:
        target_deploy = ctx.query.get_previous(source_deploy_id)
        if not target_deploy:
            console.print(f"[red]✗ 未找到上一个成功发布记录[/red]")
            sys.exit(1)
    elif target:
        target_deploy = ctx.query.get_by_id(target)
        if not target_deploy:
            console.print(f"[red]✗ 未找到目标发布记录: {target}[/red]")
            sys.exit(1)
    else:
        console.print("[yellow]请使用 --target 指定目标版本，或使用 --auto 自动选择上一个版本[/yellow]")
        sys.exit(1)

    console.print()
    console.rule("[bold cyan]🔄 开始生成回滚计划[/bold cyan]")
    console.print()

    ctx.console_renderer.print_deployment_info(source, "源版本 (当前)")
    ctx.console_renderer.print_deployment_info(target_deploy, "目标版本 (回滚到)")

    console.print()
    console.rule("[bold cyan]🔍 差异分析[/bold cyan]")

    plan, check_report, diff_summary = ctx.rollback_planner.generate_plan(
        source_deployment=source,
        target_deployment=target_deploy,
        all_deployments=ctx.query.list_all()
    )

    console.print()
    ctx.console_renderer.print_diff_summary(diff_summary)

    console.print()
    ctx.console_renderer.print_check_report(check_report)

    console.print()
    ctx.console_renderer.print_rollback_plan(plan)

    commands = ctx.rollback_planner.generate_rollback_commands(plan)
    console.print()
    ctx.console_renderer.print_commands(commands)

    if check_report.has_blockers:
        console.print()
        console.print(Panel.fit(
            "[bold red]⚠️  检测到严重阻塞问题，不建议继续回滚！[/bold red]",
            border_style="red"
        ))

    report = RollbackReport(
        plan=plan,
        check_report=check_report,
        diff_summary=diff_summary,
        source_deployment=source,
        target_deployment=target_deploy
    )

    save_path = ctx.execution_tracker.save_report(report)
    console.print(f"\n[green]✓ 回滚报告已保存到: {save_path}[/green]")

    ctx._last_report = report
    ctx._last_plan = plan


@cli.command()
@click.argument('source_deploy_id')
@click.option('--target', '-t', default=None, help='目标发布ID')
@click.option('--auto', '-a', is_flag=True, help='自动回滚到上一个成功发布')
@click.option('--dry-run', is_flag=True, help='仅模拟执行，不实际执行命令')
@click.option('--yes', '-y', is_flag=True, help='自动确认所有步骤')
@click.option('--output', '-o', default=None, help='导出报告的路径')
@click.option('--format', '-f', default='markdown',
              type=click.Choice(['json', 'yaml', 'markdown', 'html']),
              help='报告导出格式')
@pass_context
def rollback(ctx: RollbackHelperContext, source_deploy_id: str, target: Optional[str],
             auto: bool, dry_run: bool, yes: bool, output: Optional[str], format: str):
    """执行回滚操作"""
    ctx.init()

    source = ctx.query.get_by_id(source_deploy_id)
    if not source:
        console.print(f"[red]✗ 未找到源发布记录: {source_deploy_id}[/red]")
        sys.exit(1)

    if auto:
        target_deploy = ctx.query.get_previous(source_deploy_id)
        if not target_deploy:
            console.print(f"[red]✗ 未找到上一个成功发布记录[/red]")
            sys.exit(1)
    elif target:
        target_deploy = ctx.query.get_by_id(target)
        if not target_deploy:
            console.print(f"[red]✗ 未找到目标发布记录: {target}[/red]")
            sys.exit(1)
    else:
        console.print("[yellow]请使用 --target 指定目标版本，或使用 --auto 自动选择上一个版本[/yellow]")
        sys.exit(1)

    console.print()
    console.rule("[bold cyan]🔄 开始回滚流程[/bold cyan]")
    console.print()

    plan, check_report, diff_summary = ctx.rollback_planner.generate_plan(
        source_deployment=source,
        target_deployment=target_deploy,
        all_deployments=ctx.query.list_all()
    )

    if check_report.has_blockers:
        console.print()
        console.print(Panel.fit(
            "[bold red]⚠️  检测到严重阻塞问题，回滚已终止！[/bold red]\n"
            "请使用 `rollback-helper plan` 命令查看详细检查结果。",
            border_style="red"
        ))
        sys.exit(1)

    if not yes:
        console.print()
        confirm = input("确认开始回滚？(yes/NO): ")
        if confirm.lower() not in ['yes', 'y']:
            console.print("[yellow]回滚已取消[/yellow]")
            sys.exit(0)

    console.print()
    ctx.console_renderer.print_check_report(check_report)
    ctx.console_renderer.print_diff_summary(diff_summary)
    ctx.console_renderer.print_rollback_plan(plan)

    console.print()
    console.rule("[bold cyan]▶️  执行回滚步骤[/bold cyan]")

    executor = StepExecutor(
        tracker=ctx.execution_tracker,
        auto_confirm=yes,
        dry_run=dry_run
    )

    result = executor.execute_plan(plan, stop_on_failure=True)

    console.print()
    if result.success:
        console.print(Panel.fit(
            "[bold green]✓ 回滚执行成功！[/bold green]\n"
            f"计划ID: {result.plan_id}\n"
            f"总耗时: {result.overall_result}",
            border_style="green"
        ))
    else:
        console.print(Panel.fit(
            f"[bold red]✗ 回滚执行失败[/bold red]\n"
            f"计划ID: {result.plan_id}\n"
            f"错误: {result.overall_result}",
            border_style="red"
        ))

    report = RollbackReport(
        plan=plan,
        check_report=check_report,
        diff_summary=diff_summary,
        source_deployment=source,
        target_deployment=target_deploy,
        execution_result=result
    )

    if output:
        output_path = output
        if format == 'json':
            ctx.report_exporter.export_json(report, output_path)
        elif format == 'yaml':
            ctx.report_exporter.export_yaml(report, output_path)
        elif format == 'markdown':
            ctx.report_exporter.export_markdown(report, output_path)
        elif format == 'html':
            ctx.report_exporter.export_html(report, output_path)
        console.print(f"\n[green]✓ 报告已导出到: {output_path}[/green]")
    else:
        default_name = f"rollback_report_{result.plan_id}.md"
        ctx.report_exporter.export_markdown(report, default_name)
        console.print(f"\n[green]✓ 报告已保存到: {default_name}[/green]")


@cli.command()
@click.option('--service', '-s', default=None, help='按服务名筛选')
@click.option('--environment', '-e', default=None, help='按环境筛选')
@click.option('--limit', '-n', default=20, help='显示最近N条记录')
@pass_context
def history(ctx: RollbackHelperContext, service: Optional[str], environment: Optional[str],
            limit: int):
    """查看回滚执行历史"""
    ctx.init()

    records = ctx.execution_tracker.list_executions(
        service_name=service,
        environment=environment,
        limit=limit
    )

    if not records:
        console.print("[yellow]没有找到回滚执行历史[/yellow]")
        return

    from rich.table import Table
    table = Table(title=f"📜 回滚执行历史 (共 {len(records)} 条)", show_lines=True)
    table.add_column("计划ID", style="cyan", no_wrap=True)
    table.add_column("源版本", style="yellow")
    table.add_column("目标版本", style="green")
    table.add_column("服务", style="blue")
    table.add_column("环境", style="blue")
    table.add_column("开始时间", justify="center")
    table.add_column("状态", justify="center")
    table.add_column("结果")

    for record in records:
        status = "✅ 成功" if record['success'] else "❌ 失败"
        status_color = "green" if record['success'] else "red"

        table.add_row(
            record['plan_id'],
            record['source_deploy_id'],
            record['target_deploy_id'],
            record['service_name'],
            record['environment'],
            record['start_time'] and datetime.fromisoformat(record['start_time']).strftime('%Y-%m-%d %H:%M') or "-",
            f"[{status_color}]{status}[/{status_color}]",
            record['overall_result'] or "-"
        )

    console.print(table)


@cli.command()
@click.argument('plan_id')
@pass_context
def show_execution(ctx: RollbackHelperContext, plan_id: str):
    """查看指定回滚执行的详细信息"""
    ctx.init()

    result = ctx.execution_tracker.get_execution(plan_id)
    if not result:
        console.print(f"[red]✗ 未找到执行记录: {plan_id}[/red]")
        sys.exit(1)

    from rich.table import Table

    status = "✅ 成功" if result.success else "❌ 失败"
    status_color = "green" if result.success else "red"

    console.print(Panel.fit(
        f"[bold]计划ID:[/bold] {result.plan_id}\n"
        f"[bold]状态:[/bold] [{status_color}]{status}[/{status_color}]\n"
        f"[bold]开始时间:[/bold] {result.start_time.strftime('%Y-%m-%d %H:%M:%S') if result.start_time else '-'}\n"
        f"[bold]结束时间:[/bold] {result.end_time.strftime('%Y-%m-%d %H:%M:%S') if result.end_time else '-'}\n"
        f"[bold]结果:[/bold] {result.overall_result}",
        title="📊 执行详情",
        border_style=status_color
    ))

    if result.steps_executed:
        table = Table(title="🔧 执行步骤", show_lines=True)
        table.add_column("#", justify="right", width=4)
        table.add_column("步骤ID", style="cyan")
        table.add_column("步骤标题", style="green")
        table.add_column("状态", justify="center")
        table.add_column("耗时", justify="center")
        table.add_column("结果")

        for i, step in enumerate(result.steps_executed, 1):
            status_colors = {
                'pending': 'dim',
                'running': 'yellow',
                'completed': 'green',
                'failed': 'red',
                'skipped': 'blue'
            }
            color = status_colors.get(step.status.value, 'white')

            duration = "-"
            if step.start_time and step.end_time:
                duration_secs = (step.end_time - step.start_time).total_seconds()
                duration = f"{duration_secs:.1f}s"

            table.add_row(
                str(i),
                step.step_id,
                step.title,
                f"[{color}]{step.status.value}[/{color}]",
                duration,
                step.error_message or step.result or "-"
            )

        console.print(table)

    if result.output_log:
        from rich.syntax import Syntax
        log_content = "\n".join(result.output_log)
        console.print(Panel(Syntax(log_content, "log", theme="monokai"),
                          title="📝 执行日志"))


@cli.command()
@click.argument('source_deploy_id')
@click.argument('target_deploy_id')
@click.option('--output', '-o', required=True, help='导出文件路径')
@click.option('--format', '-f', default='markdown',
              type=click.Choice(['json', 'yaml', 'markdown', 'html']),
              help='报告格式')
@pass_context
def export(ctx: RollbackHelperContext, source_deploy_id: str, target_deploy_id: str,
           output: str, format: str):
    """导出回滚报告"""
    ctx.init()

    source = ctx.query.get_by_id(source_deploy_id)
    if not source:
        console.print(f"[red]✗ 未找到源发布记录: {source_deploy_id}[/red]")
        sys.exit(1)

    target = ctx.query.get_by_id(target_deploy_id)
    if not target:
        console.print(f"[red]✗ 未找到目标发布记录: {target_deploy_id}[/red]")
        sys.exit(1)

    plan, check_report, diff_summary = ctx.rollback_planner.generate_plan(
        source_deployment=source,
        target_deployment=target,
        all_deployments=ctx.query.list_all()
    )

    report = RollbackReport(
        plan=plan,
        check_report=check_report,
        diff_summary=diff_summary,
        source_deployment=source,
        target_deployment=target
    )

    if format == 'json':
        ctx.report_exporter.export_json(report, output)
    elif format == 'yaml':
        ctx.report_exporter.export_yaml(report, output)
    elif format == 'markdown':
        ctx.report_exporter.export_markdown(report, output)
    elif format == 'html':
        ctx.report_exporter.export_html(report, output)

    console.print(f"[green]✓ 报告已导出到: {output}[/green]")


@click.group()
def standalone_commands():
    """独立命令组（无需数据源）"""
    pass


@standalone_commands.command('generate-example')
@click.option('--output', '-o', default='examples/deployments.json',
              help='示例数据输出路径')
def standalone_generate_example(output: str):
    """生成示例发布记录数据"""
    import json
    from pathlib import Path

    examples_dir = Path('examples')
    examples_dir.mkdir(exist_ok=True)

    example_data = {
        "deployments": [
            {
                "deploy_id": "DEPLOY-20260617-003",
                "service_name": "user-service",
                "environment": "production",
                "deploy_time": "2026-06-17T14:30:00",
                "deployer": "zhang.san",
                "status": "success",
                "image": {
                    "repository": "registry.example.com",
                    "name": "user-service",
                    "tag": "v2.3.1",
                    "digest": "sha256:abc123def456",
                    "build_time": "2026-06-17T10:00:00"
                },
                "config_version": {
                    "version": "config-v2.3.0",
                    "config_path": "k8s/production/user-service/config-v2.3.0.yaml",
                    "environment": "production",
                    "change_summary": "增加Redis连接池配置"
                },
                "database_changes": [
                    {
                        "script_name": "V2026061701__add_user_preferences.sql",
                        "script_path": "db/migrations/V2026061701__add_user_preferences.sql",
                        "version": "2026061701",
                        "is_reversible": True,
                        "rollback_script_path": "db/migrations/U2026061701__drop_user_preferences.sql",
                        "description": "新增用户偏好设置表"
                    }
                ],
                "change_summary": "新增用户偏好设置功能，优化登录流程",
                "rollback_note": "回滚时需要先执行数据库回滚脚本",
                "source_commit": "abc123def4567890"
            },
            {
                "deploy_id": "DEPLOY-20260616-002",
                "service_name": "user-service",
                "environment": "production",
                "deploy_time": "2026-06-16T16:00:00",
                "deployer": "li.si",
                "status": "success",
                "image": {
                    "repository": "registry.example.com",
                    "name": "user-service",
                    "tag": "v2.3.0",
                    "digest": "sha256:def456abc123",
                    "build_time": "2026-06-16T14:00:00"
                },
                "config_version": {
                    "version": "config-v2.2.0",
                    "config_path": "k8s/production/user-service/config-v2.2.0.yaml",
                    "environment": "production",
                    "change_summary": "调整JVM内存参数"
                },
                "database_changes": [],
                "change_summary": "修复用户信息更新Bug",
                "rollback_note": "",
                "source_commit": "def456abc1237890"
            },
            {
                "deploy_id": "DEPLOY-20260615-001",
                "service_name": "user-service",
                "environment": "production",
                "deploy_time": "2026-06-15T10:30:00",
                "deployer": "wang.wu",
                "status": "success",
                "image": {
                    "repository": "registry.example.com",
                    "name": "user-service",
                    "tag": "v2.2.0",
                    "digest": "sha256:123abc456def",
                    "build_time": "2026-06-15T08:00:00"
                },
                "config_version": {
                    "version": "config-v2.2.0",
                    "config_path": "k8s/production/user-service/config-v2.2.0.yaml",
                    "environment": "production"
                },
                "database_changes": [
                    {
                        "script_name": "V2026061501__add_user_index.sql",
                        "script_path": "db/migrations/V2026061501__add_user_index.sql",
                        "version": "2026061501",
                        "is_reversible": False,
                        "description": "为用户表添加索引（不可回滚）"
                    }
                ],
                "change_summary": "用户列表查询性能优化",
                "rollback_note": "包含不可回滚的数据库变更，回滚需DBA介入",
                "source_commit": "123abc456def7890"
            },
            {
                "deploy_id": "DEPLOY-20260617-004",
                "service_name": "order-service",
                "environment": "production",
                "deploy_time": "2026-06-17T11:00:00",
                "deployer": "zhao.liu",
                "status": "failed",
                "image": {
                    "repository": "registry.example.com",
                    "name": "order-service",
                    "tag": "v1.5.0",
                    "digest": "sha256:789xyz012uvw",
                    "build_time": "2026-06-17T09:00:00"
                },
                "config_version": {
                    "version": "config-v1.5.0",
                    "config_path": "k8s/production/order-service/config-v1.5.0.yaml",
                    "environment": "production"
                },
                "database_changes": [],
                "change_summary": "订单创建流程重构",
                "rollback_note": "发布失败，需要回滚",
                "source_commit": "789xyz012uvw3456"
            },
            {
                "deploy_id": "DEPLOY-20260616-005",
                "service_name": "order-service",
                "environment": "production",
                "deploy_time": "2026-06-16T15:00:00",
                "deployer": "qian.qi",
                "status": "success",
                "image": {
                    "repository": "registry.example.com",
                    "name": "order-service",
                    "tag": "v1.4.2",
                    "digest": "sha256:uvw789xyz012",
                    "build_time": "2026-06-16T12:00:00"
                },
                "config_version": {
                    "version": "config-v1.4.0",
                    "config_path": "k8s/production/order-service/config-v1.4.0.yaml",
                    "environment": "production"
                },
                "database_changes": [],
                "change_summary": "修复订单超时问题",
                "rollback_note": "",
                "source_commit": "uvw789xyz0123456"
            }
        ]
    }

    output_path = Path(output)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(example_data, f, indent=2, ensure_ascii=False)

    console.print(f"[green]✓ 示例数据已生成: {output_path}[/green]")
    console.print("\n使用示例:")
    console.print(f"  rollback-helper -d {output} list")
    console.print(f"  rollback-helper -d {output} show DEPLOY-20260617-003")
    console.print(f"  rollback-helper -d {output} plan DEPLOY-20260617-003 --auto")


def main():
    """主入口函数"""
    try:
        if len(sys.argv) > 1 and sys.argv[1] == 'generate-example':
            standalone_commands()
        else:
            cli()
    except Exception as e:
        console.print(f"\n[red]✗ 错误: {str(e)}[/red]")
        if '--verbose' in sys.argv or '-v' in sys.argv:
            import traceback
            console.print(f"\n[dim]{traceback.format_exc()}[/dim]")
        sys.exit(1)


if __name__ == '__main__':
    main()
