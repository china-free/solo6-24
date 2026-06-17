import os
import json
import uuid
from datetime import datetime
from typing import List, Optional, Dict, Any, Callable
from dataclasses import dataclass, asdict
import sqlite3
from pathlib import Path

from .models import (
    ExecutionResult, RollbackPlan, RollbackStep,
    StepStatus, RollbackReport
)


class ExecutionTracker:
    """回滚执行追踪器，负责记录和管理执行结果"""

    def __init__(self, storage_path: str = "rollback_history"):
        self.storage_path = Path(storage_path)
        self.storage_path.mkdir(parents=True, exist_ok=True)
        self._init_database()

    def _init_database(self) -> None:
        """初始化 SQLite 数据库"""
        db_path = self.storage_path / "rollback_history.db"
        self.conn = sqlite3.connect(str(db_path))
        self.conn.row_factory = sqlite3.Row
        self._create_tables()

    def _create_tables(self) -> None:
        """创建数据库表"""
        cursor = self.conn.cursor()

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS rollback_executions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                plan_id TEXT UNIQUE NOT NULL,
                source_deploy_id TEXT NOT NULL,
                target_deploy_id TEXT NOT NULL,
                service_name TEXT NOT NULL,
                environment TEXT NOT NULL,
                start_time TEXT,
                end_time TEXT,
                success INTEGER DEFAULT 0,
                overall_result TEXT,
                created_at TEXT NOT NULL
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS rollback_steps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                execution_id INTEGER,
                step_id TEXT NOT NULL,
                step_type TEXT NOT NULL,
                title TEXT NOT NULL,
                command TEXT,
                status TEXT NOT NULL,
                start_time TEXT,
                end_time TEXT,
                result TEXT,
                error_message TEXT,
                FOREIGN KEY (execution_id) REFERENCES rollback_executions(id)
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS execution_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                execution_id INTEGER,
                timestamp TEXT NOT NULL,
                level TEXT NOT NULL,
                message TEXT NOT NULL,
                FOREIGN KEY (execution_id) REFERENCES rollback_executions(id)
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS execution_metadata (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                execution_id INTEGER,
                key TEXT NOT NULL,
                value TEXT,
                FOREIGN KEY (execution_id) REFERENCES rollback_executions(id)
            )
        ''')

        self.conn.commit()

    def create_execution(self, plan: RollbackPlan) -> ExecutionResult:
        """创建新的执行记录"""
        result = ExecutionResult(
            plan_id=f"rbk-{uuid.uuid4().hex[:12]}",
            start_time=datetime.now()
        )

        cursor = self.conn.cursor()
        cursor.execute('''
            INSERT INTO rollback_executions 
            (plan_id, source_deploy_id, target_deploy_id, service_name, environment, 
             start_time, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (
            result.plan_id,
            plan.source_deploy_id,
            plan.target_deploy_id,
            plan.service_name,
            plan.environment,
            result.start_time.isoformat(),
            datetime.now().isoformat()
        ))

        execution_id = cursor.lastrowid

        for step in plan.steps:
            cursor.execute('''
                INSERT INTO rollback_steps
                (execution_id, step_id, step_type, title, command, status)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', (
                execution_id,
                step.step_id,
                step.step_type.value,
                step.title,
                step.command,
                step.status.value
            ))

        self.conn.commit()

        result.metadata['_db_id'] = execution_id
        return result

    def start_step(self, execution_id: str, step: RollbackStep) -> None:
        """记录步骤开始执行"""
        step.start_time = datetime.now()
        step.status = StepStatus.RUNNING

        cursor = self.conn.cursor()
        cursor.execute('''
            UPDATE rollback_steps 
            SET status = ?, start_time = ?
            WHERE execution_id = (SELECT id FROM rollback_executions WHERE plan_id = ?)
            AND step_id = ?
        ''', (
            step.status.value,
            step.start_time.isoformat(),
            execution_id,
            step.step_id
        ))
        self.conn.commit()

    def complete_step(self, execution_id: str, step: RollbackStep,
                      success: bool, result: Optional[str] = None,
                      error_message: Optional[str] = None) -> None:
        """记录步骤完成"""
        step.end_time = datetime.now()
        step.status = StepStatus.COMPLETED if success else StepStatus.FAILED
        step.result = result
        step.error_message = error_message

        cursor = self.conn.cursor()
        cursor.execute('''
            UPDATE rollback_steps 
            SET status = ?, end_time = ?, result = ?, error_message = ?
            WHERE execution_id = (SELECT id FROM rollback_executions WHERE plan_id = ?)
            AND step_id = ?
        ''', (
            step.status.value,
            step.end_time.isoformat(),
            result,
            error_message,
            execution_id,
            step.step_id
        ))
        self.conn.commit()

    def skip_step(self, execution_id: str, step: RollbackStep,
                  reason: str = "") -> None:
        """记录步骤被跳过"""
        step.end_time = datetime.now()
        step.status = StepStatus.SKIPPED
        step.result = reason

        cursor = self.conn.cursor()
        cursor.execute('''
            UPDATE rollback_steps 
            SET status = ?, end_time = ?, result = ?
            WHERE execution_id = (SELECT id FROM rollback_executions WHERE plan_id = ?)
            AND step_id = ?
        ''', (
            step.status.value,
            step.end_time.isoformat(),
            reason,
            execution_id,
            step.step_id
        ))
        self.conn.commit()

    def add_log(self, execution_id: str, message: str,
                level: str = "info") -> None:
        """添加执行日志"""
        cursor = self.conn.cursor()
        cursor.execute('''
            INSERT INTO execution_logs (execution_id, timestamp, level, message)
            VALUES ((SELECT id FROM rollback_executions WHERE plan_id = ?), ?, ?, ?)
        ''', (
            execution_id,
            datetime.now().isoformat(),
            level,
            message
        ))
        self.conn.commit()

    def add_metadata(self, execution_id: str, key: str, value: Any) -> None:
        """添加元数据"""
        cursor = self.conn.cursor()
        cursor.execute('''
            INSERT INTO execution_metadata (execution_id, key, value)
            VALUES ((SELECT id FROM rollback_executions WHERE plan_id = ?), ?, ?)
        ''', (
            execution_id,
            key,
            json.dumps(value, ensure_ascii=False, default=str)
        ))
        self.conn.commit()

    def complete_execution(self, result: ExecutionResult,
                           success: bool, overall_result: str = "") -> None:
        """完成执行记录"""
        result.end_time = datetime.now()
        result.success = success
        result.overall_result = overall_result

        cursor = self.conn.cursor()
        cursor.execute('''
            UPDATE rollback_executions 
            SET end_time = ?, success = ?, overall_result = ?
            WHERE plan_id = ?
        ''', (
            result.end_time.isoformat(),
            1 if success else 0,
            overall_result,
            result.plan_id
        ))
        self.conn.commit()

        self._save_execution_to_file(result)

    def _save_execution_to_file(self, result: ExecutionResult) -> None:
        """将执行结果保存到 JSON 文件"""
        file_name = f"{result.plan_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        file_path = self.storage_path / file_name

        data = {
            "plan_id": result.plan_id,
            "start_time": result.start_time.isoformat() if result.start_time else None,
            "end_time": result.end_time.isoformat() if result.end_time else None,
            "success": result.success,
            "overall_result": result.overall_result,
            "output_log": result.output_log,
            "steps_executed": [
                {
                    "step_id": s.step_id,
                    "step_type": s.step_type.value,
                    "title": s.title,
                    "command": s.command,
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

        with open(file_path, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

    def get_execution(self, plan_id: str) -> Optional[ExecutionResult]:
        """根据计划ID获取执行结果"""
        cursor = self.conn.cursor()

        cursor.execute('SELECT * FROM rollback_executions WHERE plan_id = ?', (plan_id,))
        exec_row = cursor.fetchone()
        if not exec_row:
            return None

        cursor.execute('''
            SELECT * FROM rollback_steps 
            WHERE execution_id = ? 
            ORDER BY id
        ''', (exec_row['id'],))
        step_rows = cursor.fetchall()

        cursor.execute('''
            SELECT message FROM execution_logs 
            WHERE execution_id = ? 
            ORDER BY timestamp
        ''', (exec_row['id'],))
        log_rows = cursor.fetchall()

        cursor.execute('''
            SELECT key, value FROM execution_metadata 
            WHERE execution_id = ?
        ''', (exec_row['id'],))
        meta_rows = cursor.fetchall()

        result = ExecutionResult(
            plan_id=exec_row['plan_id'],
            start_time=datetime.fromisoformat(exec_row['start_time']) if exec_row['start_time'] else None,
            end_time=datetime.fromisoformat(exec_row['end_time']) if exec_row['end_time'] else None,
            success=bool(exec_row['success']),
            overall_result=exec_row['overall_result'] or "",
            output_log=[row['message'] for row in log_rows],
            metadata={row['key']: json.loads(row['value']) for row in meta_rows}
        )

        for row in step_rows:
            step = RollbackStep(
                step_id=row['step_id'],
                step_type=row['step_type'],
                title=row['title'],
                description="",
                command=row['command'] or "",
                expected_result="",
                status=StepStatus(row['status']),
                start_time=datetime.fromisoformat(row['start_time']) if row['start_time'] else None,
                end_time=datetime.fromisoformat(row['end_time']) if row['end_time'] else None,
                result=row['result'],
                error_message=row['error_message']
            )
            result.steps_executed.append(step)

        return result

    def list_executions(self, service_name: Optional[str] = None,
                        environment: Optional[str] = None,
                        limit: int = 20) -> List[Dict[str, Any]]:
        """列出执行历史"""
        cursor = self.conn.cursor()
        query = 'SELECT * FROM rollback_executions'
        params = []
        conditions = []

        if service_name:
            conditions.append('service_name = ?')
            params.append(service_name)
        if environment:
            conditions.append('environment = ?')
            params.append(environment)

        if conditions:
            query += ' WHERE ' + ' AND '.join(conditions)

        query += ' ORDER BY created_at DESC LIMIT ?'
        params.append(limit)

        cursor.execute(query, params)
        rows = cursor.fetchall()

        return [
            {
                'plan_id': row['plan_id'],
                'source_deploy_id': row['source_deploy_id'],
                'target_deploy_id': row['target_deploy_id'],
                'service_name': row['service_name'],
                'environment': row['environment'],
                'start_time': row['start_time'],
                'end_time': row['end_time'],
                'success': bool(row['success']),
                'overall_result': row['overall_result'],
                'created_at': row['created_at']
            }
            for row in rows
        ]

    def save_report(self, report: RollbackReport) -> str:
        """保存完整的回滚报告"""
        file_name = f"report_{report.plan.service_name}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        file_path = self.storage_path / file_name

        from .report_generator import ReportExporter
        exporter = ReportExporter()
        exporter.export_json(report, str(file_path))

        return str(file_path)


class StepExecutor:
    """步骤执行器，负责实际执行回滚步骤"""

    def __init__(self, tracker: ExecutionTracker,
                 auto_confirm: bool = False,
                 dry_run: bool = False):
        self.tracker = tracker
        self.auto_confirm = auto_confirm
        self.dry_run = dry_run
        self.pre_hooks: List[Callable] = []
        self.post_hooks: List[Callable] = []

    def add_pre_hook(self, hook: Callable) -> None:
        """添加执行前钩子"""
        self.pre_hooks.append(hook)

    def add_post_hook(self, hook: Callable) -> None:
        """添加执行后钩子"""
        self.post_hooks.append(hook)

    def execute_plan(self, plan: RollbackPlan,
                     stop_on_failure: bool = True) -> ExecutionResult:
        """执行完整的回滚计划"""
        result = self.tracker.create_execution(plan)

        for hook in self.pre_hooks:
            try:
                hook(plan, result)
            except Exception as e:
                self.tracker.add_log(result.plan_id, f"Pre-hook failed: {e}", "error")

        success = True
        overall_result = ""

        for i, step in enumerate(plan.steps, 1):
            if not self._confirm_step(i, step):
                self.tracker.skip_step(result.plan_id, step, "用户跳过")
                self.tracker.add_log(result.plan_id, f"Step {i} skipped by user")
                continue

            step_result, step_error = self._execute_step(i, step, result.plan_id)

            if not step_result and stop_on_failure:
                success = False
                overall_result = f"回滚失败于步骤 {i}: {step_error}"
                self.tracker.add_log(result.plan_id, f"Rollback stopped at step {i}: {step_error}", "error")
                break

        if success:
            overall_result = "回滚执行完成，所有步骤均已通过"

        for hook in self.post_hooks:
            try:
                hook(plan, result, success)
            except Exception as e:
                self.tracker.add_log(result.plan_id, f"Post-hook failed: {e}", "error")

        self.tracker.complete_execution(result, success, overall_result)
        return result

    def _confirm_step(self, step_num: int, step: RollbackStep) -> bool:
        """确认是否执行步骤"""
        if self.dry_run:
            print(f"[DRY RUN] 跳过步骤 {step_num}: {step.title}")
            return False

        if self.auto_confirm:
            return True

        if not step.manual_verification_required:
            return True

        response = input(f"\n是否执行步骤 {step_num}: {step.title}? (y/N): ")
        return response.lower() in ['y', 'yes']

    def _execute_step(self, step_num: int, step: RollbackStep,
                      execution_id: str) -> tuple[bool, Optional[str]]:
        """执行单个步骤"""
        self.tracker.start_step(execution_id, step)
        self.tracker.add_log(execution_id, f"开始执行步骤 {step_num}: {step.title}")

        if self.dry_run:
            self.tracker.add_log(execution_id, f"[DRY RUN] 命令: {step.command}")
            self.tracker.complete_step(execution_id, step, True, "Dry run completed")
            return True, None

        try:
            import subprocess
            result = subprocess.run(
                step.command,
                shell=True,
                capture_output=True,
                text=True,
                timeout=300
            )

            if result.returncode == 0:
                self.tracker.complete_step(
                    execution_id, step, True,
                    result.stdout or "执行成功"
                )
                self.tracker.add_log(
                    execution_id,
                    f"步骤 {step_num} 执行成功: {step.title}"
                )
                return True, None
            else:
                error_msg = result.stderr or f"命令执行失败，退出码: {result.returncode}"
                self.tracker.complete_step(
                    execution_id, step, False,
                    error_message=error_msg
                )
                self.tracker.add_log(
                    execution_id,
                    f"步骤 {step_num} 执行失败: {error_msg}",
                    "error"
                )
                return False, error_msg

        except subprocess.TimeoutExpired as e:
            error_msg = f"命令执行超时: {e}"
            self.tracker.complete_step(
                execution_id, step, False,
                error_message=error_msg
            )
            self.tracker.add_log(execution_id, error_msg, "error")
            return False, error_msg

        except Exception as e:
            error_msg = f"执行异常: {str(e)}"
            self.tracker.complete_step(
                execution_id, step, False,
                error_message=error_msg
            )
            self.tracker.add_log(execution_id, error_msg, "error")
            return False, error_msg
