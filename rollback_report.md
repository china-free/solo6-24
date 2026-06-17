# 回滚报告 - user-service

**生成时间**: 2026-06-17 14:34:25
**服务**: user-service
**环境**: production

## 📦 版本信息

| 项目 | 源版本 | 目标版本 |
|------|--------|----------|
| 发布ID | DEPLOY-20260617-003 | DEPLOY-20260616-002 |
| 发布时间 | 2026-06-17 14:30:00 | 2026-06-16 16:00:00 |
| 发布人 | zhang.san | li.si |
| 镜像 | `registry.example.com/user-service:v2.3.1` | `registry.example.com/user-service:v2.3.0` |
| 配置版本 | config-v2.3.0 | config-v2.2.0 |

## 🔍 依赖检查

- **总检查项**: 7
- **通过**: 6
- **失败**: 1
- **严重阻塞**: False
- **错误**: True
- **警告**: True

| 检查项 | 状态 | 严重程度 | 消息 |
|--------|------|----------|------|
| target_version_existence | ✅ 通过 | info | 目标版本 DEPLOY-20260616-002 存在且有效 |
| database_reversibility | ✅ 通过 | warning | 数据库版本存在差异，需要执行回滚脚本 |
| image_config_match | ✅ 通过 | info | 目标版本的镜像与配置版本匹配正常 |
| image_availability | ✅ 通过 | info | 镜像 registry.example.com/user-service:v2.3.0 在仓库中可用 |
| config_file_existence | ❌ 失败 | error | 配置文件不存在: k8s/production/user-service/config-v2.2.0.yaml |
| version_compatibility | ✅ 通过 | info | 版本兼容，可以安全回滚: v2.3.1 -> v2.3.0 |
| deployment_chain | ✅ 通过 | info | 发布链完整，中间没有失败的发布 |

## 📋 变更摘要

### IMAGE

| 字段 | 变更类型 | 源值 | 目标值 |
|------|----------|------|--------|
| image.tag | modified | v2.3.1 | v2.3.0 |
| image.digest | modified | sha256:abc123def456 | sha256:def456abc123 |

### CONFIG

| 字段 | 变更类型 | 源值 | 目标值 |
|------|----------|------|--------|
| config.version | modified | config-v2.3.0 | config-v2.2.0 |
| config.config_path | modified | k8s/production/user-service/config-v2.3.0.yaml | k8s/production/user-service/config-v2.2.0.yaml |

### DATABASE

| 字段 | 变更类型 | 源值 | 目标值 |
|------|----------|------|--------|
| database.2026061701 | removed | V2026061701__add_user_preferences.sql | - |

### METADATA

| 字段 | 变更类型 | 源值 | 目标值 |
|------|----------|------|--------|
| change_summary | modified | 新增用户偏好设置功能，优化登录流程 | 修复用户信息更新Bug |
| rollback_note | modified | 回滚时需要先执行数据库回滚脚本 |  |
| source_commit | modified | abc123def4567890 | def456abc1237890 |

## 📝 回滚计划

**预计总耗时**: 46 分钟

### ⚠️  警告

- [错误] 配置文件不存在: k8s/production/user-service/config-v2.2.0.yaml
- 数据库变更回滚涉及 1 个版本，请仔细核对回滚脚本
- 包含需要手动回滚的数据库变更，需要DBA介入确认

### 📌 备注

- 源版本: DEPLOY-20260617-003 (镜像: v2.3.1, 配置: config-v2.3.0)
- 目标版本: DEPLOY-20260616-002 (镜像: v2.3.0, 配置: config-v2.2.0)
- 服务: user-service, 环境: production
- 发布人: zhang.san, 发布时间: 2026-06-17 14:30:00
- 源版本变更摘要: 新增用户偏好设置功能，优化登录流程
- 源版本回滚说明: 回滚时需要先执行数据库回滚脚本
- 目标版本变更摘要: 修复用户信息更新Bug
- 注意: 存在 1 个警告，请详细查看检查报告

### 🔧 回滚步骤

| # | 类型 | 步骤 | 预计耗时 | 手动验证 | 命令 |
|---|------|------|----------|----------|------|
| 1 | verify | 回滚前准备 | 3 min | 是 | `echo '确认回滚操作已获授权，相关人员已通知'` |
| 2 | database | 回滚数据库变更 2026061701 | 10 min | 否 | `mysql -u user -p < db/migrations/U2026061701__drop_user_preferences.sql` |
| 3 | traffic | 摘除服务流量 | 5 min | 否 | `kubectl -n production set deployment user-service replicas=0` |
| 4 | config | 回滚配置版本 | 3 min | 是 | `kubectl -n production apply -f k8s/production/user-service/config-v2.2.0.yaml` |
| 5 | image | 回滚镜像版本 | 5 min | 否 | 查看详情 |
| 6 | service | 恢复服务实例 | 5 min | 否 | `kubectl -n production set deployment user-service replicas=3` |
| 7 | traffic | 恢复服务流量 | 5 min | 是 | `kubectl -n production rollout status deployment/user-service --watch` |
| 8 | verify | 回滚结果验证 | 10 min | 是 | 查看详情 |

### 📜 详细命令

```bash
# Step 01: 回滚前准备
# ⚠️  需要手动验证
echo '确认回滚操作已获授权，相关人员已通知'

# Step 02: 回滚数据库变更 2026061701
mysql -u user -p < db/migrations/U2026061701__drop_user_preferences.sql

# Step 03: 摘除服务流量
kubectl -n production set deployment user-service replicas=0

# Step 04: 回滚配置版本
# ⚠️  需要手动验证
kubectl -n production apply -f k8s/production/user-service/config-v2.2.0.yaml

# Step 05: 回滚镜像版本
kubectl -n production set image deployment/user-service user-service=registry.example.com/user-service:v2.3.0

# Step 06: 恢复服务实例
kubectl -n production set deployment user-service replicas=3

# Step 07: 恢复服务流量
# ⚠️  需要手动验证
kubectl -n production rollout status deployment/user-service --watch

# Step 08: 回滚结果验证
# ⚠️  需要手动验证
kubectl -n production get pods -l app=user-service -o wide ; curl -s http://user-service.production.svc/health | python -m json.tool

```