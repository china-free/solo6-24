import json
import os
from datetime import datetime
from typing import List, Optional, Dict, Any
from dataclasses import asdict

import yaml
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.text import Text
from rich.tree import Tree
from rich.syntax import Syntax
from jinja2 import Template

from .models import (
    RollbackReport, DiffSummary, DependencyCheckReport,
    CheckSeverity, RollbackPlan, DeploymentRecord,
    RollbackStep, StepStatus
)


class ConsoleRenderer:
    """终端显示渲染器"""

    def __init__(self):
        self.console = Console()

    def _get_severity_color(self, severity: CheckSeverity) -> str:
        colors = {
            CheckSeverity.INFO: "blue",
            CheckSeverity.WARNING: "yellow",
            CheckSeverity.ERROR: "red",
            CheckSeverity.BLOCKER: "bright_red",
        }
        return colors.get(severity, "white")

    def _get_change_type_color(self, change_type: str) -> str:
        colors = {
            "added": "green",
            "removed": "red",
            "modified": "yellow",
            "unchanged": "dim",
        }
        return colors.get(change_type, "white")

    def _format_value(self, value: Any, max_len: int = 50) -> str:
        if value is None:
            return "[dim]无[/dim]"
        s = str(value)
        if len(s) > max_len:
            return s[:max_len] + "..."
        return s

    def print_diff_summary(self, diffs: List[DiffSummary]) -> None:
        """打印差异摘要到终端"""
        if not diffs:
            self.console.print(Panel("[green]源版本与目标版本无差异[/green]",
                                   title="差异摘要"))
            return

        categories = {}
        for diff in diffs:
            if diff.category not in categories:
                categories[diff.category] = []
            categories[diff.category].append(diff)

        root = Tree("[bold cyan]📋 差异摘要[/bold cyan]")

        category_titles = {
            "image": "🖼️  镜像",
            "config": "⚙️  配置",
            "database": "🗄️  数据库",
            "metadata": "📝  元数据",
        }

        for category, category_diffs in categories.items():
            title = category_titles.get(category, category)
            changed = [d for d in category_diffs if d.change_type != 'unchanged']
            if not changed:
                continue
            cat_node = root.add(f"[bold]{title}[/bold] ({len(changed)} 处变更)")

            for diff in changed:
                color = self._get_change_type_color(diff.change_type)
                change_symbols = {
                    "added": "+ ",
                    "removed": "- ",
                    "modified": "~ ",
                }
                symbol = change_symbols.get(diff.change_type, "  ")

                diff_node = cat_node.add(
                    f"[{color}]{symbol}{diff.field}[/{color}]"
                )

                if diff.change_type == "added":
                    diff_node.add(
                        f"[green]新增: {self._format_value(diff.target_value)}[/green]"
                    )
                elif diff.change_type == "removed":
                    diff_node.add(
                        f"[red]移除: {self._format_value(diff.source_value)}[/red]"
                    )
                elif diff.change_type == "modified":
                    diff_node.add(
                        f"[red]- {self._format_value(diff.source_value)}[/red]"
                    )
                    diff_node.add(
                        f"[green]+ {self._format_value(diff.target_value)}[/green]"
                    )

        self.console.print(root)

    def print_check_report(self, report: DependencyCheckReport) -> None:
        """打印依赖检查报告到终端"""
        table = Table(title="🔍 回滚前依赖检查", show_lines=True)
        table.add_column("检查项", style="cyan", no_wrap=True)
        table.add_column("状态", justify="center", width=8)
        table.add_column("严重程度", justify="center")
        table.add_column("消息", overflow="fold")

        severity_stats = {s: 0 for s in CheckSeverity}
        passed_count = 0
        failed_count = 0

        for check in report.checks:
            status = "✅" if check.passed else "❌"
            if check.passed:
                passed_count += 1
            else:
                failed_count += 1
            severity_stats[check.severity] += 1

            severity_color = self._get_severity_color(check.severity)
            severity_text = Text(check.severity.value, style=severity_color)

            table.add_row(
                check.name,
                status,
                severity_text,
                check.message
            )

        self.console.print(table)

        stats_text = Text()
        stats_text.append(f"通过: {passed_count} ", style="green")
        stats_text.append(f"失败: {failed_count} ", style="red")
        for severity, count in severity_stats.items():
            if count > 0:
                color = self._get_severity_color(severity)
                stats_text.append(f"{severity.value}: {count} ", style=color)

        self.console.print(Panel(stats_text, title="📊 检查统计"))

        if report.has_blockers:
            self.console.print(
                Panel.fit(
                    "[bold red]⚠️  存在严重阻塞性问题，不建议继续回滚！[/bold red]",
                    border_style="red"
                )
            )
        elif report.has_errors:
            self.console.print(
                Panel.fit(
                    "[bold yellow]⚠️  存在错误，建议先修复再继续回滚[/bold yellow]",
                    border_style="yellow"
                )
            )
        elif report.has_warnings:
            self.console.print(
                Panel.fit(
                    "[bold yellow]⚠️  存在警告，请谨慎操作[/bold yellow]",
                    border_style="yellow"
                )
            )
        else:
            self.console.print(
                Panel.fit(
                    "[bold green]✓ 所有检查通过，可以安全回滚[/bold green]",
                    border_style="green"
                )
            )

    def print_rollback_plan(self, plan: RollbackPlan) -> None:
        """打印回滚计划到终端"""
        self.console.print(f"\n[bold cyan]📋 回滚计划[/bold cyan]")
        self.console.print(f"服务: [yellow]{plan.service_name}[/yellow] | "
                          f"环境: [yellow]{plan.environment}[/yellow] | "
                          f"预计耗时: [green]{plan.total_estimated_minutes} 分钟[/green]")
        self.console.print(f"源版本: [red]{plan.source_deploy_id}[/red] → "
                          f"目标版本: [green]{plan.target_deploy_id}[/green]")

        if plan.notes:
            notes_panel = Panel("\n".join(f"• {note}" for note in plan.notes),
                              title="📝 备注",
                              border_style="blue")
            self.console.print(notes_panel)

        if plan.warnings:
            warnings_text = "\n".join(f"⚠️  {warning}" for warning in plan.warnings)
            warnings_panel = Panel(warnings_text,
                                  title="🚨 警告",
                                  border_style="yellow")
            self.console.print(warnings_panel)

        table = Table(title="🔧 回滚步骤", show_lines=True)
        table.add_column("#", justify="right", width=4)
        table.add_column("类型", width=10)
        table.add_column("步骤标题", style="cyan")
        table.add_column("预计耗时", justify="center", width=8)
        table.add_column("手动验证", justify="center", width=8)
        table.add_column("状态", justify="center", width=8)

        type_icons = {
            "database": "🗄️",
            "config": "⚙️",
            "image": "🖼️",
            "service": "🔄",
            "traffic": "🌐",
            "verify": "✅",
        }

        for i, step in enumerate(plan.steps, 1):
            icon = type_icons.get(step.step_type.value, "📌")
            status_color = {
                StepStatus.PENDING: "dim",
                StepStatus.RUNNING: "yellow",
                StepStatus.COMPLETED: "green",
                StepStatus.FAILED: "red",
                StepStatus.SKIPPED: "blue",
            }.get(step.status, "white")

            manual = "⚠️ 是" if step.manual_verification_required else "否"

            table.add_row(
                str(i),
                f"{icon} {step.step_type.value}",
                step.title,
                f"{step.estimated_duration_minutes} min",
                manual,
                f"[{status_color}]{step.status.value}[/{status_color}]"
            )

        self.console.print(table)

    def print_deployment_info(self, deployment: DeploymentRecord, title: str = "发布信息") -> None:
        """打印发布信息到终端"""
        grid = Table.grid(expand=True)
        grid.add_column(style="bold cyan", width=15)
        grid.add_column()

        grid.add_row("发布ID:", deployment.deploy_id)
        grid.add_row("服务名:", deployment.service_name)
        grid.add_row("环境:", deployment.environment)
        grid.add_row("发布时间:", deployment.deploy_time.strftime("%Y-%m-%d %H:%M:%S"))
        grid.add_row("发布人:", deployment.deployer)
        grid.add_row("状态:", f"[{'green' if deployment.status.value == 'success' else 'red'}]{deployment.status.value}[/]")
        grid.add_row("镜像:", f"{deployment.image.repository}/{deployment.image.name}:{deployment.image.tag}")
        grid.add_row("配置版本:", deployment.config_version.version)
        if deployment.source_commit:
            grid.add_row("代码提交:", deployment.source_commit)
        if deployment.change_summary:
            grid.add_row("变更摘要:", deployment.change_summary)
        if deployment.rollback_note:
            grid.add_row("回滚说明:", deployment.rollback_note)
        if deployment.database_changes:
            grid.add_row("数据库变更:", f"{len(deployment.database_changes)} 个脚本")

        self.console.print(Panel(grid, title=f"📦 {title}", border_style="cyan"))

    def print_commands(self, commands: str) -> None:
        """打印命令列表到终端"""
        syntax = Syntax(commands, "bash", theme="monokai", line_numbers=True)
        self.console.print(Panel(syntax, title="📜 回滚命令列表", border_style="magenta"))


class ReportExporter:
    """报告导出器"""

    def __init__(self, template_dir: Optional[str] = None):
        self.template_dir = template_dir

    def export_json(self, report: RollbackReport, output_path: str) -> str:
        """导出 JSON 格式报告"""
        data = self._report_to_dict(report)
        with open(output_path, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False, default=str)
        return output_path

    def export_yaml(self, report: RollbackReport, output_path: str) -> str:
        """导出 YAML 格式报告"""
        data = self._report_to_dict(report)
        with open(output_path, 'w', encoding='utf-8') as f:
            yaml.dump(data, f, default_flow_style=False, allow_unicode=True)
        return output_path

    def export_markdown(self, report: RollbackReport, output_path: str) -> str:
        """导出 Markdown 格式报告"""
        md_content = self._generate_markdown(report)
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(md_content)
        return output_path

    def export_html(self, report: RollbackReport, output_path: str) -> str:
        """导出 HTML 格式报告"""
        html_content = self._generate_html(report)
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(html_content)
        return output_path

    def _report_to_dict(self, report: RollbackReport) -> Dict[str, Any]:
        """将报告转换为字典"""
        return {
            "generated_at": report.generated_at.isoformat(),
            "source_deployment": self._deployment_to_dict(report.source_deployment),
            "target_deployment": self._deployment_to_dict(report.target_deployment),
            "check_report": {
                "target_deploy_id": report.check_report.target_deploy_id,
                "timestamp": report.check_report.timestamp.isoformat(),
                "has_blockers": report.check_report.has_blockers,
                "has_errors": report.check_report.has_errors,
                "has_warnings": report.check_report.has_warnings,
                "checks": [
                    {
                        "name": c.name,
                        "severity": c.severity.value,
                        "passed": c.passed,
                        "message": c.message,
                        "details": c.details
                    }
                    for c in report.check_report.checks
                ]
            },
            "diff_summary": [
                {
                    "field": d.field,
                    "source_value": d.source_value,
                    "target_value": d.target_value,
                    "change_type": d.change_type,
                    "category": d.category
                }
                for d in report.diff_summary
            ],
            "plan": {
                "source_deploy_id": report.plan.source_deploy_id,
                "target_deploy_id": report.plan.target_deploy_id,
                "service_name": report.plan.service_name,
                "environment": report.plan.environment,
                "created_at": report.plan.created_at.isoformat(),
                "total_estimated_minutes": report.plan.total_estimated_minutes,
                "notes": report.plan.notes,
                "warnings": report.plan.warnings,
                "steps": [
                    {
                        "step_id": s.step_id,
                        "step_type": s.step_type.value,
                        "title": s.title,
                        "description": s.description,
                        "command": s.command,
                        "expected_result": s.expected_result,
                        "prerequisites": s.prerequisites,
                        "manual_verification_required": s.manual_verification_required,
                        "estimated_duration_minutes": s.estimated_duration_minutes,
                        "status": s.status.value
                    }
                    for s in report.plan.steps
                ]
            },
            "execution_result": self._execution_result_to_dict(report.execution_result)
            if report.execution_result else None
        }

    def _deployment_to_dict(self, deployment: DeploymentRecord) -> Dict[str, Any]:
        return {
            "deploy_id": deployment.deploy_id,
            "service_name": deployment.service_name,
            "environment": deployment.environment,
            "deploy_time": deployment.deploy_time.isoformat(),
            "deployer": deployment.deployer,
            "status": deployment.status.value,
            "image": {
                "repository": deployment.image.repository,
                "name": deployment.image.name,
                "tag": deployment.image.tag,
                "digest": deployment.image.digest,
                "full_image": deployment.image.full_image
            },
            "config_version": {
                "version": deployment.config_version.version,
                "config_path": deployment.config_version.config_path,
                "environment": deployment.config_version.environment,
                "change_summary": deployment.config_version.change_summary
            },
            "database_changes": [
                {
                    "script_name": c.script_name,
                    "script_path": c.script_path,
                    "version": c.version,
                    "is_reversible": c.is_reversible,
                    "rollback_script_path": c.rollback_script_path,
                    "description": c.description
                }
                for c in deployment.database_changes
            ],
            "change_summary": deployment.change_summary,
            "rollback_note": deployment.rollback_note,
            "source_commit": deployment.source_commit,
            "metadata": deployment.metadata
        }

    def _execution_result_to_dict(self, result) -> Dict[str, Any]:
        return {
            "plan_id": result.plan_id,
            "start_time": result.start_time.isoformat() if result.start_time else None,
            "end_time": result.end_time.isoformat() if result.end_time else None,
            "success": result.success,
            "overall_result": result.overall_result,
            "output_log": result.output_log,
            "steps_executed": [
                {
                    "step_id": s.step_id,
                    "title": s.title,
                    "status": s.status.value,
                    "start_time": s.start_time.isoformat() if s.start_time else None,
                    "end_time": s.end_time.isoformat() if s.end_time else None,
                    "result": s.result,
                    "error_message": s.error_message
                }
                for s in result.steps_executed
            ],
            "metadata": result.metadata
        }

    def _generate_markdown(self, report: RollbackReport) -> str:
        """生成 Markdown 格式报告"""
        md = []
        md.append(f"# 回滚报告 - {report.plan.service_name}")
        md.append("")
        md.append(f"**生成时间**: {report.generated_at.strftime('%Y-%m-%d %H:%M:%S')}")
        md.append(f"**服务**: {report.plan.service_name}")
        md.append(f"**环境**: {report.plan.environment}")
        md.append("")

        md.append("## 📦 版本信息")
        md.append("")
        md.append(f"| 项目 | 源版本 | 目标版本 |")
        md.append(f"|------|--------|----------|")
        md.append(f"| 发布ID | {report.source_deployment.deploy_id} | {report.target_deployment.deploy_id} |")
        md.append(f"| 发布时间 | {report.source_deployment.deploy_time.strftime('%Y-%m-%d %H:%M:%S')} | {report.target_deployment.deploy_time.strftime('%Y-%m-%d %H:%M:%S')} |")
        md.append(f"| 发布人 | {report.source_deployment.deployer} | {report.target_deployment.deployer} |")
        md.append(f"| 镜像 | `{report.source_deployment.image.full_image}` | `{report.target_deployment.image.full_image}` |")
        md.append(f"| 配置版本 | {report.source_deployment.config_version.version} | {report.target_deployment.config_version.version} |")
        md.append("")

        md.append("## 🔍 依赖检查")
        md.append("")
        check_report = report.check_report
        md.append(f"- **总检查项**: {len(check_report.checks)}")
        md.append(f"- **通过**: {sum(1 for c in check_report.checks if c.passed)}")
        md.append(f"- **失败**: {sum(1 for c in check_report.checks if not c.passed)}")
        md.append(f"- **严重阻塞**: {check_report.has_blockers}")
        md.append(f"- **错误**: {check_report.has_errors}")
        md.append(f"- **警告**: {check_report.has_warnings}")
        md.append("")
        md.append("| 检查项 | 状态 | 严重程度 | 消息 |")
        md.append("|--------|------|----------|------|")
        for check in check_report.checks:
            status = "✅ 通过" if check.passed else "❌ 失败"
            md.append(f"| {check.name} | {status} | {check.severity.value} | {check.message} |")
        md.append("")

        md.append("## 📋 变更摘要")
        md.append("")
        if report.diff_summary:
            categories = {}
            for d in report.diff_summary:
                if d.change_type == 'unchanged':
                    continue
                if d.category not in categories:
                    categories[d.category] = []
                categories[d.category].append(d)

            for category, diffs in categories.items():
                md.append(f"### {category.upper()}")
                md.append("")
                md.append("| 字段 | 变更类型 | 源值 | 目标值 |")
                md.append("|------|----------|------|--------|")
                for d in diffs:
                    source_val = self._format_value(d.source_value)
                    target_val = self._format_value(d.target_value)
                    md.append(f"| {d.field} | {d.change_type} | {source_val} | {target_val} |")
                md.append("")
        else:
            md.append("_无差异_")
            md.append("")

        md.append("## 📝 回滚计划")
        md.append("")
        md.append(f"**预计总耗时**: {report.plan.total_estimated_minutes} 分钟")
        md.append("")

        if report.plan.warnings:
            md.append("### ⚠️  警告")
            md.append("")
            for w in report.plan.warnings:
                md.append(f"- {w}")
            md.append("")

        if report.plan.notes:
            md.append("### 📌 备注")
            md.append("")
            for n in report.plan.notes:
                md.append(f"- {n}")
            md.append("")

        md.append("### 🔧 回滚步骤")
        md.append("")
        md.append("| # | 类型 | 步骤 | 预计耗时 | 手动验证 | 命令 |")
        md.append("|---|------|------|----------|----------|------|")
        for i, step in enumerate(report.plan.steps, 1):
            manual = "是" if step.manual_verification_required else "否"
            cmd = f"`{step.command}`" if len(step.command) < 80 else f"查看详情"
            md.append(f"| {i} | {step.step_type.value} | {step.title} | {step.estimated_duration_minutes} min | {manual} | {cmd} |")
        md.append("")

        md.append("### 📜 详细命令")
        md.append("")
        md.append("```bash")
        for i, step in enumerate(report.plan.steps, 1):
            md.append(f"# Step {i:02d}: {step.title}")
            if step.manual_verification_required:
                md.append("# ⚠️  需要手动验证")
            md.append(step.command)
            md.append("")
        md.append("```")

        return "\n".join(md)

    def _generate_html(self, report: RollbackReport) -> str:
        """生成 HTML 格式报告"""
        template_str = """
<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>回滚报告 - {{ report.plan.service_name }}</title>
    <style>
        body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; margin: 20px; background: #f5f5f5; }
        .container { max-width: 1200px; margin: 0 auto; background: white; padding: 30px; border-radius: 8px; box-shadow: 0 2px 10px rgba(0,0,0,0.1); }
        h1 { color: #333; border-bottom: 3px solid #007bff; padding-bottom: 10px; }
        h2 { color: #007bff; margin-top: 30px; }
        h3 { color: #495057; }
        table { width: 100%; border-collapse: collapse; margin: 15px 0; }
        th, td { padding: 12px; text-align: left; border-bottom: 1px solid #ddd; }
        th { background: #f8f9fa; font-weight: 600; }
        tr:hover { background: #f8f9fa; }
        .success { color: #28a745; }
        .warning { color: #ffc107; }
        .error { color: #dc3545; }
        .blocker { color: #dc3545; font-weight: bold; }
        pre { background: #272822; color: #f8f8f2; padding: 15px; border-radius: 4px; overflow-x: auto; }
        code { background: #f8f9fa; padding: 2px 6px; border-radius: 3px; }
        .badge { display: inline-block; padding: 3px 8px; border-radius: 12px; font-size: 12px; font-weight: 600; }
        .badge-success { background: #d4edda; color: #155724; }
        .badge-warning { background: #fff3cd; color: #856404; }
        .badge-error { background: #f8d7da; color: #721c24; }
        .info-box { background: #e9ecef; padding: 15px; border-radius: 4px; margin: 15px 0; }
        .metadata { color: #6c757d; font-size: 14px; }
    </style>
</head>
<body>
    <div class="container">
        <h1>🔄 回滚报告 - {{ report.plan.service_name }}</h1>
        <p class="metadata">
            生成时间: {{ report.generated_at.strftime('%Y-%m-%d %H:%M:%S') }} |
            环境: {{ report.plan.environment }}
        </p>

        <h2>📦 版本信息</h2>
        <table>
            <tr><th>项目</th><th>源版本</th><th>目标版本</th></tr>
            <tr><td>发布ID</td><td><code>{{ report.source_deployment.deploy_id }}</code></td><td><code>{{ report.target_deployment.deploy_id }}</code></td></tr>
            <tr><td>发布时间</td><td>{{ report.source_deployment.deploy_time.strftime('%Y-%m-%d %H:%M:%S') }}</td><td>{{ report.target_deployment.deploy_time.strftime('%Y-%m-%d %H:%M:%S') }}</td></tr>
            <tr><td>发布人</td><td>{{ report.source_deployment.deployer }}</td><td>{{ report.target_deployment.deployer }}</td></tr>
            <tr><td>镜像</td><td><code>{{ report.source_deployment.image.full_image }}</code></td><td><code>{{ report.target_deployment.image.full_image }}</code></td></tr>
            <tr><td>配置版本</td><td>{{ report.source_deployment.config_version.version }}</td><td>{{ report.target_deployment.config_version.version }}</td></tr>
        </table>

        <h2>🔍 依赖检查</h2>
        <div class="info-box">
            <strong>检查统计:</strong>
            总计 {{ report.check_report.checks|length }} 项 |
            <span class="badge badge-success">通过 {{ report.check_report.checks|selectattr('passed')|list|length }}</span> |
            <span class="badge badge-error">失败 {{ report.check_report.checks|rejectattr('passed')|list|length }}</span>
        </div>
        <table>
            <tr><th>检查项</th><th>状态</th><th>严重程度</th><th>消息</th></tr>
            {% for check in report.check_report.checks %}
            <tr>
                <td>{{ check.name }}</td>
                <td>{% if check.passed %}<span class="success">✅ 通过</span>{% else %}<span class="error">❌ 失败</span>{% endif %}</td>
                <td><span class="{{ check.severity.value }}">{{ check.severity.value }}</span></td>
                <td>{{ check.message }}</td>
            </tr>
            {% endfor %}
        </table>

        <h2>📋 变更摘要</h2>
        {% if report.diff_summary %}
            {% set categories = {} %}
            {% for d in report.diff_summary %}
                {% if d.change_type != 'unchanged' %}
                    {% if d.category not in categories %}
                        {% set _ = categories.update({d.category: []}) %}
                    {% endif %}
                    {% set _ = categories[d.category].append(d) %}
                {% endif %}
            {% endfor %}

            {% for category, diffs in categories.items() %}
            <h3>{{ category.upper() }}</h3>
            <table>
                <tr><th>字段</th><th>变更类型</th><th>源值</th><th>目标值</th></tr>
                {% for d in diffs %}
                <tr>
                    <td><code>{{ d.field }}</code></td>
                    <td>{{ d.change_type }}</td>
                    <td>{{ d.source_value or '-' }}</td>
                    <td>{{ d.target_value or '-' }}</td>
                </tr>
                {% endfor %}
            </table>
            {% endfor %}
        {% else %}
            <p>无差异</p>
        {% endif %}

        <h2>📝 回滚计划</h2>
        <div class="info-box">
            <strong>预计总耗时:</strong> {{ report.plan.total_estimated_minutes }} 分钟
        </div>

        {% if report.plan.warnings %}
        <h3>⚠️  警告</h3>
        <ul>
            {% for w in report.plan.warnings %}
            <li class="warning">{{ w }}</li>
            {% endfor %}
        </ul>
        {% endif %}

        {% if report.plan.notes %}
        <h3>📌 备注</h3>
        <ul>
            {% for n in report.plan.notes %}
            <li>{{ n }}</li>
            {% endfor %}
        </ul>
        {% endif %}

        <h3>🔧 回滚步骤</h3>
        <table>
            <tr><th>#</th><th>类型</th><th>步骤</th><th>预计耗时</th><th>手动验证</th></tr>
            {% for i, step in enumerate(report.plan.steps, 1) %}
            <tr>
                <td>{{ i }}</td>
                <td>{{ step.step_type.value }}</td>
                <td>{{ step.title }}</td>
                <td>{{ step.estimated_duration_minutes }} min</td>
                <td>{% if step.manual_verification_required %}⚠️ 是{% else %}否{% endif %}</td>
            </tr>
            {% endfor %}
        </table>

        <h3>📜 详细命令</h3>
        <pre><code>{% for i, step in enumerate(report.plan.steps, 1) %}
# Step {{ '%02d' % i }}: {{ step.title }}
{% if step.manual_verification_required %}# ⚠️  需要手动验证
{% endif %}{{ step.command }}

{% endfor %}</code></pre>
    </div>
</body>
</html>
        """
        template = Template(template_str)
        return template.render(report=report, enumerate=enumerate)

    def _format_value(self, value: Any, max_len: int = 60) -> str:
        if value is None:
            return "-"
        s = str(value)
        if len(s) > max_len:
            return s[:max_len] + "..."
        return s
