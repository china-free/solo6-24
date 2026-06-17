import json
import re
from datetime import datetime
from typing import Dict, List, Optional, Tuple, Any
from dataclasses import dataclass

import yaml

from .models import DeploymentRecord, ImageInfo, ConfigVersion


@dataclass
class VersionMapping:
    """镜像与配置版本的映射关系"""
    image_tag: str
    config_version: str
    service_name: str
    environment: str
    valid_from: datetime
    valid_to: Optional[datetime] = None
    is_active: bool = True
    metadata: Dict[str, Any] = None

    def __post_init__(self):
        if self.metadata is None:
            self.metadata = {}


class VersionMapper:
    """镜像与配置版本映射管理器"""

    def __init__(self, mapping_file: Optional[str] = None):
        self.mapping_file = mapping_file
        self.mappings: List[VersionMapping] = []
        if mapping_file:
            self.load_mappings(mapping_file)

    def load_mappings(self, file_path: str) -> None:
        """从文件加载映射关系"""
        if file_path.endswith('.json'):
            with open(file_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        elif file_path.endswith(('.yaml', '.yml')):
            with open(file_path, 'r', encoding='utf-8') as f:
                data = yaml.safe_load(f)
        else:
            raise ValueError(f"不支持的映射文件格式: {file_path}")

        mappings_data = data.get('mappings', []) if isinstance(data, dict) else data
        self.mappings = []
        for item in mappings_data:
            valid_from = item.get('valid_from')
            if isinstance(valid_from, str):
                from dateutil import parser as date_parser
                valid_from = date_parser.parse(valid_from)
            elif not isinstance(valid_from, datetime):
                valid_from = datetime.now()

            valid_to = item.get('valid_to')
            if isinstance(valid_to, str):
                from dateutil import parser as date_parser
                valid_to = date_parser.parse(valid_to)

            mapping = VersionMapping(
                image_tag=item.get('image_tag', ''),
                config_version=item.get('config_version', ''),
                service_name=item.get('service_name', ''),
                environment=item.get('environment', ''),
                valid_from=valid_from,
                valid_to=valid_to,
                is_active=item.get('is_active', True),
                metadata=item.get('metadata', {})
            )
            self.mappings.append(mapping)

    def save_mappings(self, file_path: Optional[str] = None) -> None:
        """保存映射关系到文件"""
        save_path = file_path or self.mapping_file
        if not save_path:
            raise ValueError("未指定保存路径")

        data = {
            'mappings': [
                {
                    'image_tag': m.image_tag,
                    'config_version': m.config_version,
                    'service_name': m.service_name,
                    'environment': m.environment,
                    'valid_from': m.valid_from.isoformat(),
                    'valid_to': m.valid_to.isoformat() if m.valid_to else None,
                    'is_active': m.is_active,
                    'metadata': m.metadata
                }
                for m in self.mappings
            ]
        }

        if save_path.endswith('.json'):
            with open(save_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        elif save_path.endswith(('.yaml', '.yml')):
            with open(save_path, 'w', encoding='utf-8') as f:
                yaml.dump(data, f, default_flow_style=False, allow_unicode=True)
        else:
            raise ValueError(f"不支持的映射文件格式: {save_path}")

    def add_mapping(self, mapping: VersionMapping) -> None:
        """添加新的映射关系"""
        self.mappings.append(mapping)

    def get_config_version_for_image(self,
                                     image_tag: str,
                                     service_name: str,
                                     environment: str,
                                     at_time: Optional[datetime] = None) -> Optional[str]:
        """根据镜像标签获取对应的配置版本"""
        check_time = at_time or datetime.now()
        candidates = [
            m for m in self.mappings
            if (m.image_tag == image_tag and
                m.service_name == service_name and
                m.environment == environment and
                m.is_active and
                m.valid_from <= check_time and
                (m.valid_to is None or check_time <= m.valid_to))
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda m: m.valid_from, reverse=True)
        return candidates[0].config_version

    def get_image_tag_for_config(self,
                                 config_version: str,
                                 service_name: str,
                                 environment: str,
                                 at_time: Optional[datetime] = None) -> Optional[str]:
        """根据配置版本获取对应的镜像标签"""
        check_time = at_time or datetime.now()
        candidates = [
            m for m in self.mappings
            if (m.config_version == config_version and
                m.service_name == service_name and
                m.environment == environment and
                m.is_active and
                m.valid_from <= check_time and
                (m.valid_to is None or check_time <= m.valid_to))
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda m: m.valid_from, reverse=True)
        return candidates[0].image_tag

    def validate_deployment_mapping(self, deployment: DeploymentRecord) -> Tuple[bool, List[str]]:
        """验证部署记录中的镜像与配置版本是否匹配"""
        errors = []
        image_tag = deployment.image.tag
        config_version = deployment.config_version.version
        service_name = deployment.service_name
        environment = deployment.environment
        deploy_time = deployment.deploy_time

        expected_config = self.get_config_version_for_image(
            image_tag, service_name, environment, deploy_time
        )

        if expected_config and expected_config != config_version:
            errors.append(
                f"镜像 {image_tag} 预期配置版本为 {expected_config}, "
                f"实际使用 {config_version}"
            )

        return len(errors) == 0, errors

    def build_mappings_from_deployments(self, deployments: List[DeploymentRecord]) -> None:
        """从发布记录中自动构建映射关系"""
        seen_keys = set()
        self.mappings = []

        sorted_deploys = sorted(deployments, key=lambda d: d.deploy_time)
        for deploy in sorted_deploys:
            key = (deploy.image.tag, deploy.service_name, deploy.environment)
            if key in seen_keys:
                continue
            seen_keys.add(key)

            mapping = VersionMapping(
                image_tag=deploy.image.tag,
                config_version=deploy.config_version.version,
                service_name=deploy.service_name,
                environment=deploy.environment,
                valid_from=deploy.deploy_time,
                metadata={
                    'deploy_id': deploy.deploy_id,
                    'source': 'auto_built_from_deployments'
                }
            )
            self.mappings.append(mapping)


class VersionMatcher:
    """版本模式匹配器，支持语义化版本和自定义模式"""

    SEMVER_PATTERN = re.compile(
        r'^v?(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)'
        r'(?:-(?P<prerelease>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?'
        r'(?:\+(?P<build>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$'
    )

    @staticmethod
    def parse_semver(tag: str) -> Optional[Dict[str, Any]]:
        """解析语义化版本标签"""
        match = VersionMatcher.SEMVER_PATTERN.match(tag)
        if not match:
            return None
        return {
            'major': int(match.group('major')),
            'minor': int(match.group('minor')),
            'patch': int(match.group('patch')),
            'prerelease': match.group('prerelease'),
            'build': match.group('build')
        }

    @staticmethod
    def compare_versions(v1: str, v2: str) -> int:
        """比较两个语义化版本，返回-1, 0, 1"""
        p1 = VersionMatcher.parse_semver(v1)
        p2 = VersionMatcher.parse_semver(v2)

        if p1 is None or p2 is None:
            if v1 == v2:
                return 0
            return -1 if v1 < v2 else 1

        for key in ['major', 'minor', 'patch']:
            if p1[key] != p2[key]:
                return -1 if p1[key] < p2[key] else 1

        if p1['prerelease'] and not p2['prerelease']:
            return -1
        if not p1['prerelease'] and p2['prerelease']:
            return 1
        if p1['prerelease'] and p2['prerelease']:
            if p1['prerelease'] < p2['prerelease']:
                return -1
            if p1['prerelease'] > p2['prerelease']:
                return 1

        return 0

    @staticmethod
    def is_compatible(source_tag: str, target_tag: str) -> bool:
        """检查两个版本是否兼容（同一主版本）"""
        p1 = VersionMatcher.parse_semver(source_tag)
        p2 = VersionMatcher.parse_semver(target_tag)
        if p1 is None or p2 is None:
            return True  # 非语义化版本默认兼容
        return p1['major'] == p2['major']

    @staticmethod
    def extract_commit_hash(tag: str) -> Optional[str]:
        """从标签中提取Git提交哈希"""
        patterns = [
            r'-g([0-9a-f]{7,40})$',
            r'^([0-9a-f]{7,40})$',
            r'-([0-9a-f]{7,40})-',
        ]
        for pattern in patterns:
            match = re.search(pattern, tag)
            if match:
                return match.group(1)
        return None
