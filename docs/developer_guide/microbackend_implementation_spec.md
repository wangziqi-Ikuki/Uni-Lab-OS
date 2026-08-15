# 微后端实现规范：字段契约与三数据库落地

> 基线：`integrate/microbackend-fields-db-20260813`（c875a420 + origin/feat/site-model-dev 合并）。
> 机器可读的表所有权清单见 `unilabos/storage/table_contracts.py`；本档是给人读的字段契约。

## 1. 三个 SQLite 数据库

Edge 微后端持久化拆为三个独立文件（路径解析见 `unilabos/storage/paths.py`，默认
`~/.unilabos/` 下）。**`edge_control.db` 不属于本契约范围**（边缘控制平面独立演进）。

| 数据库 | 建表模块 | 表 | 视图 |
|---|---|---|---|
| `inventory.db`（schema v8） | `unilabos.app.scheduler.inventory.store` | 18 | 4 兼容视图 |
| `device_state.db` | `unilabos.app.scheduler.device_state` | 2 | — |
| `workflow_history.db` | `unilabos.app.scheduler.history` + `unilabos.workflow.store` 共库 | 18 | — |

逐表清单以 `table_contracts.py` 为唯一真相，`tests/storage/test_table_contracts.py`
真实建库对比 sqlite_master，增删表未登记会直接红。

**前端实体目录建议**：`inventory.db` 的 canonical 表（material / material_inventory /
site / resource_template 系列 / lab_* / inventory_*）与 `workflow_history.db` 的
workflow 定义 + task/job 域适合进前端实体目录；4 个兼容视图（material_instance 等）
仅供旧 Edge-local 语义过渡，前端不应新增依赖；`device_state.db` 两张表、
sync_/processed_command 等同步幂等表只经领域 API 消费，不进实体目录。

## 2. inventory.db schema v8（Site v1 字段落地）

v7→v8 迁移（`store.py::_migrate`）给 `site` 表新增列，全部幂等、旧库原地升级：

| 列 | 类型 | 说明 |
|---|---|---|
| `site_index` | TEXT（JSON 编码） | 规范 index。整数存 `'3'`、字符串存 `'"A1"'`；迁移时从 `sort_order` 回填 |
| `visible` | INTEGER (0/1) | 默认 1 |
| `rotation_x/y/z` | REAL | 默认 0 |
| `parent_link` | TEXT | 默认 `''` |
| `template_name` | TEXT | Site 所属模板稳定名（canonical `resource_template.name`） |

既有 v7 列继续使用：`position_x/y/z`、`width/length/depth`、`content_type`、
`allowed_resource_template_uuids`、`occupied_material_uuid`、`sort_order`（兼容保留，
新代码读写 `site_index`）。

## 3. 字段映射：label/name、index/sort_order

| 新 API（ResourceSite v1） | DB 列（site 表） | 旧字段/说明 |
|---|---|---|
| `label` | `name` | 旧 API 的 `name`；对外新 API 一律用 `label` |
| `index` | `site_index`（JSON 编码 TEXT） | 旧 `sort_order`（INTEGER）；v8 迁移回填后 `sort_order` 只作兼容读 |
| `position_x/y/z` | `position_x/y/z` | 取代旧嵌套 `position: {x,y,z}` |
| `width/length/depth` | `width/length/depth` | 取代旧嵌套 `size: {width,height,depth}`（height→length） |
| `rotation_x/y/z` | `rotation_x/y/z` | 取代旧嵌套 `rotation: {x,y,z}` |
| `occupied_material_uuid` | `occupied_material_uuid` | 取代旧 `occupied_by`（名字引用）；一律 UUID |
| `template_name` | `template_name` | 与所属节点根字段 `template_name` 必须一致 |
| `visible` / `parent_link` / `schema_version` | `visible` / `parent_link` / 常量 1 | v1 新增 |

**HostNode 物料查询（`/api/v1/edge/material/query` 等）输出严格 ResourceSite v1**：
不再出现嵌套 `position/size/rotation`，不再输出 `occupied_by`。实现在
`unilabos/app/scheduler/inventory/material_compat.py`（`_row_site_v1` /
`_prototype_site_v1`），节点根 `template_name` 与 sites 的 `template_name` 统一取
canonical `resource_template.name`（不是兼容视图的 display name）。

## 4. /api/v1/devices 与 /api/v1/resources 500 修复

- 根因：5610c28b 起 `HostNode.devices_config/resources_config` 换成
  `ResourceTreeSet`，`api.py` 仍 `dict(data)` → TypeError 500。修复吸收自主
  worktree 未提交改动：`_registry_config_to_dict` 用 `get_plr_nested_dict` 还原
  `{root_id: 嵌套 dict}` 老接口形状。
- 增量：`/api/v1/resources` 此前误调 `devices()`，现在走 `controller.resources()`
  读 `resources_config`。契约测试 `tests/app/test_web_device_registry_api.py`
  锁定形状与两树不互串。

## 5. site-model 评审遗留 6 项处置

| # | 问题 | 处置 |
|---|---|---|
| 1 | Host 首次上传可能早于设备 sites 实例化 | 说明：`merge_resource_sites` 的语义是「缺失 Site 不代表删除」，实例化晚到时后续快照按 UUID 合并补齐，不会把早期无 sites 的上传固化。时序本身不改（Host 上传与设备初始化解耦是设计取舍） |
| 2 | 无 available_sites 的设备不经 Adapter 更新真实 template_name | **已实现**：`device_site_adapter.apply_device_available_sites` 对无 definitions 的设备也把通用占位 `template_name`（""/"device"）升级为注册表名；显式自定义值不覆盖 |
| 3 | 已初始化后的空 sites=[] 与「尚未初始化」无法区分，可能重生成 UUID | 说明：`sync_available_sites` 显式把 None 与 [] 都当「尚未初始化」（快照只要有部分 Site 就走复用/校验路径）。持久层意外丢 sites 时确实会重生成 UUID，但 `merge_resource_sites` 对 label/index 相同而 UUID 不同的快照直接报错，冲突不会静默落库。彻底修复需要持久化「已初始化」标志位，留给 Site 定义版本化一并做 |
| 4 | Site 固定定义无版本化升级策略 | 说明：当前策略是 fail-closed —— 注册表改固定字段直接 `ValueError`（`sync_available_sites`），杜绝静默改写。版本化升级（definition_version + 迁移钩子）为后续工作，schema v8 的 `template_name` 列已为其预留身份锚点 |
| 5 | `sync_available_sites` 与 `merge_resource_sites` 对固定字段变更处理不一致 | 说明：语义不同是有意的。sync 处理「模板定义 vs 实例」：定义是权威，固定字段变更报错；merge 处理「两个实例快照合并」：incoming 是较新观测，规范字段允许刷新，仅 uuid/material_uuid/template_name 不可变字段冲突报错。两者共用 Site 身份规则（UUID 优先，label/index 冲突 fail-closed） |
| 6 | ROS add/update、barcode、position 双写对称性风险 | 说明：v8 后 Site 几何/身份只有扁平 v1 一条写路径（`site_spec.materialize_component_sites` 同时接受扁平与旧嵌套输入并归一化），HostNode 输出也只有 v1 形态，双写面已收敛到 barcode（根字段 + DB 列）一处，由 `ResourceDict` 校验保证一致；ROS add/update 路径共用 `merge_resource_sites`，无独立第二实现 |

## 6. Workflow 运行时读取端点（前端渲染面）

4 个**纯只读**端点，读 `workflow_history.db` 的运行时内部表。这些表在
`table_contracts.py` 中维持「运行时内部表」定位不变——本节端点是官方领域 API
读取面，**不等于开放通用 SQL 查询**；写路径仍只属于调度器运行时。

**通用约定**（与 workflow 域其余 API 完全一致）：

- envelope：HTTP 200 + `{"code": 0, "data": [...]}`；错误也是 HTTP 200 +
  `{"code": <业务码>, "error": {"msg": "..."}}`。
- 错误语义：路径 uuid 非法（非 UUID / nil UUID）→ `code=1000`；
  **父资源（task/job）不存在或已软删 → `code=3002`**；
  父资源存在但没有记录 → `code=0` + **空列表**（不是 404）。
- query 参数（4 个端点相同）：`limit`（可选，int ≥1，**默认不传 = 全量**）、
  `offset`（可选，int ≥0，默认 0）。非法值（limit=0、负 offset 等）→ `code=1000`。
- 软删行（`deleted_at` 非空）一律不返回。
- 时间戳为 UTC ISO-8601 字符串。「可选」字段的语义是 **DB 为 NULL 时整个键缺席**
  （不是 `null`），前端类型请标 `?:`。

### 6.1 GET `/api/v1/workflow-tasks/{task_uuid}/manual-confirmations`

人工确认待办与历史（每个 job 至多一条确认记录，task 维度跨 job 聚合）。
排序：`create_time ASC, uuid ASC`。

| 字段 | 类型 | 说明 |
|---|---|---|
| `uuid` | string | 确认记录 UUID |
| `create_time` / `update_time` | string | 记录创建/更新时间 |
| `description` | string? | 可选描述 |
| `meta_data` | object | 扩展元数据 |
| `workflow_task_uuid` | string | 所属 task |
| `workflow_node_job_uuid` | string | 所属 job |
| `status` | string | `pending` \| `approved` \| `rejected` \| `timed_out` \| `canceled` |
| `assignee_user_ids` | string[] | 指派确认人 |
| `param` | object | 确认表单参数 |
| `opened_at` | string | 开启时间 |
| `confirmed_by` | string? | 决策人（已决策时） |
| `comment` | string? | 决策备注 |
| `decision_idempotency_key` | string? | 决策幂等键 |
| `deadline_at` | string? | 超时截止 |
| `decided_at` | string? | 决策时间 |

### 6.2 GET `/api/v1/workflow-tasks/{task_uuid}/interventions`

干预记录（同一 job 可有多个 revision，至多一条 `open`）。
排序：`opened_at ASC, uuid ASC`。

| 字段 | 类型 | 说明 |
|---|---|---|
| `uuid` / `create_time` / `update_time` / `description?` / `meta_data` | 同上 | 基础字段 |
| `workflow_task_uuid` | string | 所属 task |
| `workflow_node_job_uuid` | string | 所属 job |
| `edge_agent_uuid` | string | 提出干预的 Edge agent |
| `revision` | int | 干预修订号（≥1，job 内唯一） |
| `status` | string | `open` \| `selected` \| `superseded` |
| `options` | object[] | 可选项数组 |
| `resume_control_status` | string | `active` \| `paused` |
| `selected_option` | object | 已选项内容（未决策时 `{}`） |
| `opened_at` | string | 开启时间 |
| `selected_option_id` | string? | 已选项 id（status=selected 时必有） |
| `decision_idempotency_key` | string? | 决策幂等键 |
| `edge_command_uuid` | string? | 决策下发的命令 |
| `decided_at` | string? | 决策时间 |

### 6.3 GET `/api/v1/workflow-node-jobs/{job_uuid}/results`

job 执行结果。**当前 schema 每 job 至多一条 result**（唯一索引
`ux_workflow_node_job_result_job`）；「多 attempt」体现为同 task+node 的多个
job 行（job 根字段 `attempt`），按 attempt 渲染时请先
`GET /workflow-tasks/{task}/jobs` 再逐 job 取 results。响应保持列表形状为归档
扩展留余量。排序：`committed_at ASC, uuid ASC`。

| 字段 | 类型 | 说明 |
|---|---|---|
| `uuid` / `create_time` / `update_time` / `description?` / `meta_data` | 同上 | 基础字段 |
| `workflow_node_job_uuid` | string | 所属 job |
| `edge_command_uuid` | string | 产生结果的命令 |
| `idempotency_key` | string | 结果幂等键 |
| `outcome` | string | `succeeded` \| `failed` \| `canceled` \| `timeout` |
| `return_info` | object | 返回值 |
| `error_info` | array | 错误信息数组 |
| `committed_at` | string | 提交时间 |
| `consumed_at` | string? | 被调度器消费时间 |

⚠️ DB 列 `job_access_token_hash`（执行凭据摘要）**有意不输出**，任何时候不得
加回响应。

### 6.4 GET `/api/v1/workflow-node-jobs/{job_uuid}/feedback-history`

反馈归档（每 job 多条，`sequence` 从 1 递增且 job 内唯一）。
排序：`sequence ASC`。

| 字段 | 类型 | 说明 |
|---|---|---|
| `uuid` / `create_time` / `update_time` / `description?` / `meta_data` | 同上 | 基础字段 |
| `workflow_node_job_uuid` | string | 所属 job |
| `sequence` | int | 反馈序号（≥1，自然序） |
| `feedback_type` | string | 反馈类型（自由字符串，如 `progress`） |
| `data` | object | 反馈载荷 |
| `observed_at` | string | Edge 侧观测时间 |
| `received_at` | string | 平台接收时间 |
| `idempotency_key` | string | 反馈幂等键 |
| `published_at` | string? | 已发布到前端事件流的时间 |

契约测试：`tests/app/test_workflow_runtime_read_api.py`（离线隔离建库）。

## 7. OpenTelemetry

Edge 需要的 `opentelemetry-api` / `opentelemetry-sdk` /
`opentelemetry-exporter-otlp-proto-grpc` 已回到 `unilabos/utils/requirements.txt`。
`unilabos/utils/tracing.py` 是软依赖：未安装或未开启 `UNILABOS_OTEL_ENABLED`
时全部 no-op fail-open，观测链路不影响仪器控制。
