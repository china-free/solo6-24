import json
import os
from datetime import datetime
from typing import List, Optional, Dict, Any
from pathlib import Path

import yaml
from dateutil import parser as date_parser

from .models import (
    DeploymentRecord, DeploymentStatus, ImageInfo,
    ConfigVersion, DatabaseChange
)


class DeploymentLoader:
    """加载发布记录，支持 JSON、YAML 文件和 API 接口"""

    def __init__(self, data_source: str, source_type: Optional[str] = None):
        self.data_source = data_source
        self.source_type = source_type or self._detect_source_type()

    def _detect_source_type(self) -> str:
        """自动检测数据源类型"""
        if self.data_source.startswith(('http://', 'https://')):
            return 'api'
        if self.data_source.endswith('.json'):
            return 'json'
        if self.data_source.endswith(('.yaml', '.yml')):
            return 'yaml'
        if os.path.isdir(self.data_source):
            return 'directory'
        raise ValueError(f"无法自动识别数据源类型: {self.data_source}")

    def load(self) -> List[DeploymentRecord]:
        """加载所有发布记录"""
        loaders = {
            'json': self._load_from_json,
            'yaml': self._load_from_yaml,
            'api': self._load_from_api,
            'directory': self._load_from_directory,
        }
        loader = loaders.get(self.source_type)
        if not loader:
            raise ValueError(f"不支持的数据源类型: {self.source_type}")
        return loader()

    def _load_from_json(self) -> List[DeploymentRecord]:
        """从 JSON 文件加载"""
        with open(self.data_source, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return self._parse_records(data)

    def _load_from_yaml(self) -> List[DeploymentRecord]:
        """从 YAML 文件加载"""
        with open(self.data_source, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f)
        return self._parse_records(data)

    def _load_from_api(self) -> List[DeploymentRecord]:
        """从 API 接口加载（模拟实现）"""
        import urllib.request
        try:
            with urllib.request.urlopen(self.data_source) as response:
                data = json.loads(response.read().decode('utf-8'))
            return self._parse_records(data)
        except Exception as e:
            raise ConnectionError(f"从 API 加载失败: {e}")

    def _load_from_directory(self) -> List[DeploymentRecord]:
        """从目录加载，扫描所有 JSON 和 YAML 文件"""
        records = []
        dir_path = Path(self.data_source)
        for file_path in dir_path.glob('**/*.json'):
            try:
                with open(file_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                records.extend(self._parse_records(data))
            except Exception as e:
                print(f"警告: 加载 {file_path} 失败: {e}")
        for ext in ('yaml', 'yml'):
            for file_path in dir_path.glob(f'**/*.{ext}'):
                try:
                    with open(file_path, 'r', encoding='utf-8') as f:
                        data = yaml.safe_load(f)
                    records.extend(self._parse_records(data))
                except Exception as e:
                    print(f"警告: 加载 {file_path} 失败: {e}")
        return records

    def _parse_records(self, data: Any) -> List[DeploymentRecord]:
        """解析原始数据为 DeploymentRecord 对象列表"""
        if isinstance(data, dict) and 'deployments' in data:
            data = data['deployments']
        if not isinstance(data, list):
            data = [data]

        records = []
        for item in data:
            try:
                record = self._parse_single_record(item)
                records.append(record)
            except Exception as e:
                print(f"警告: 解析记录失败: {e}, 数据: {item}")
        return records

    def _parse_single_record(self, item: Dict[str, Any]) -> DeploymentRecord:
        """解析单条发布记录"""
        deploy_time = item.get('deploy_time')
        if isinstance(deploy_time, str):
            deploy_time = date_parser.parse(deploy_time)
        elif not isinstance(deploy_time, datetime):
            deploy_time = datetime.now()

        image_data = item.get('image', {})
        image = ImageInfo(
            repository=image_data.get('repository', ''),
            name=image_data.get('name', ''),
            tag=image_data.get('tag', ''),
            digest=image_data.get('digest'),
            build_time=date_parser.parse(image_data['build_time'])
            if image_data.get('build_time') else None
        )

        config_data = item.get('config_version', {})
        config = ConfigVersion(
            version=config_data.get('version', ''),
            config_path=config_data.get('config_path', ''),
            environment=config_data.get('environment', item.get('environment', '')),
            items=config_data.get('items', {}),
            change_summary=config_data.get('change_summary')
        )

        db_changes = []
        for db_item in item.get('database_changes', []):
            db_change = DatabaseChange(
                script_name=db_item.get('script_name', ''),
                script_path=db_item.get('script_path', ''),
                version=db_item.get('version', ''),
                is_reversible=db_item.get('is_reversible', True),
                rollback_script_path=db_item.get('rollback_script_path'),
                description=db_item.get('description')
            )
            db_changes.append(db_change)

        status = item.get('status', 'success')
        if isinstance(status, str):
            status = DeploymentStatus(status.lower())

        return DeploymentRecord(
            deploy_id=item.get('deploy_id', ''),
            service_name=item.get('service_name', ''),
            environment=item.get('environment', ''),
            deploy_time=deploy_time,
            deployer=item.get('deployer', ''),
            status=status,
            image=image,
            config_version=config,
            database_changes=db_changes,
            change_summary=item.get('change_summary', ''),
            rollback_note=item.get('rollback_note', ''),
            source_commit=item.get('source_commit'),
            metadata=item.get('metadata', {})
        )


class DeploymentQuery:
    """发布记录查询工具"""

    def __init__(self, records: List[DeploymentRecord]):
        self.records = sorted(records, key=lambda r: r.deploy_time, reverse=True)

    def list_all(self) -> List[DeploymentRecord]:
        """获取所有记录，按时间倒序排列"""
        return self.records

    def get_by_id(self, deploy_id: str) -> Optional[DeploymentRecord]:
        """根据发布ID获取记录"""
        for record in self.records:
            if record.deploy_id == deploy_id:
                return record
        return None

    def filter_by_service(self, service_name: str) -> List[DeploymentRecord]:
        """按服务名筛选"""
        return [r for r in self.records if r.service_name == service_name]

    def filter_by_environment(self, environment: str) -> List[DeploymentRecord]:
        """按环境筛选"""
        return [r for r in self.records if r.environment == environment]

    def filter_by_status(self, status: DeploymentStatus) -> List[DeploymentRecord]:
        """按状态筛选"""
        return [r for r in self.records if r.status == status]

    def get_latest(self, service_name: Optional[str] = None,
                   environment: Optional[str] = None,
                   status: Optional[DeploymentStatus] = None) -> Optional[DeploymentRecord]:
        """获取最新的发布记录"""
        filtered = self.records
        if service_name:
            filtered = [r for r in filtered if r.service_name == service_name]
        if environment:
            filtered = [r for r in filtered if r.environment == environment]
        if status:
            filtered = [r for r in filtered if r.status == status]
        return filtered[0] if filtered else None

    def get_previous(self, deploy_id: str) -> Optional[DeploymentRecord]:
        """获取指定发布的上一个发布记录"""
        current = self.get_by_id(deploy_id)
        if not current:
            return None
        for record in self.records:
            if (record.deploy_time < current.deploy_time and
                    record.service_name == current.service_name and
                    record.environment == current.environment and
                    record.status == DeploymentStatus.SUCCESS):
                return record
        return None

    def get_rollback_candidates(self, deploy_id: str) -> List[DeploymentRecord]:
        """获取可作为回滚目标的发布记录列表"""
        current = self.get_by_id(deploy_id)
        if not current:
            return []
        return [
            r for r in self.records
            if (r.deploy_time < current.deploy_time and
                r.service_name == current.service_name and
                r.environment == current.environment and
                r.status == DeploymentStatus.SUCCESS)
        ]
