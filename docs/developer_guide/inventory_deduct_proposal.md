# 提案：Edge 库存扣减申请命令（inventory.deduct / inventory.deduct_reagent）

> 状态：**待拍板**（本文档只定契约，未实现任何代码）
> 分支：`integrate/placeholder-endpoints-20260813` · 提案日期：2026-08-14
> 前置事实：OpenLab 前端（unilab-edge-ui）无任何云端扣减 API 既有调用，前后端已一致同意走 Edge `inventory.*` 命令 + command_id 幂等机制。

---

## 0. 拍板摘要（一页）

**默认方案三行：**

1. 新增三个 inventory 命令走既有 `POST /api/v1/inventory/commands` 信封与幂等机制：`inventory.deduct`（扣量 + 实例化，服务 `unilabos_deduct_resource`）、`inventory.deduct_reagent`（仅扣量、不实例化，服务 `unilabos_deduct_reagent`）、`inventory.deduct_revert`（补偿回补，不做硬删除）。
2. 交互式扣减**不建 reservation**，直接 `quantity_total/quantity_available` 双减（与 workflow 预留-消费链路平行、互不污染）；账本事件 `lot.deducted` / `lot.deduct_reverted` 经既有 outbox 同步云端（event_id 去重，云端最终一致）。
3. `material_source=backend` 模式下扣减命令**不可用**（Edge 账本非权威时禁止本地扣减，前端按 `GET /api/v1/inventory/health` 的 `material_source` 字段探测，见 §5）。

**需老板确认的字段清单**（每项默认值已写入正文，改哪个说一声即可）：

| # | 决策点 | 默认选择 | 正文 |
|---|---|---|---|
| A | deduct 是否强制实例化 | 是（apply_deduct_resource 需要可查询实例） | §2.1 |
| B | deduct_reagent 是否实例化 | 否（仅扣量，set_substance 链路证据） | §2.2 / §3.② |
| C | 与 reservation 的关系 | 独立命令，不隐式建 reservation | §3.① |
| D | 撤销机制 | `inventory.deduct_revert` 补偿命令 + `revert_of` 审计关联 | §3.③ |
| E | outbox 事件命名 | `lot.deducted` / `lot.deduct_reverted`（实例复用 `instance.registered` + `origin:"deduct"`） | §2.4 |
| F | backend 模式可用性 | 不可用（拒绝，不透传）；探测字段 health.`material_source` 已实现 | §5 |
| G | payload 是否带 `operator` 展示字段 | 带（REST 路径 actor 被固定为 `edge:local-api`，需要人的归属） | §2.1 |

---

## 1. 背景与代码证据

- placeholder 标记出口：注册表构建期把 `placeholder_keys` 合入 `action_value_mappings`（`unilabos/registry/registry.py:1007-1008`），`unilabos_deduct_resource` / `unilabos_deduct_reagent` 定义在 `unilabos/registry/placeholder_type.py:57-59`。运行时与注册表两条 schema 路径已在 892dda0e 对齐，前端能稳定拿到标记。
- 消费方动作：`host_node.apply_deduct_resource`（`host_node.py:2981`）的契约是「**服务端已完成扣减并回传实际物料**」——入参 `resource` 是 dict 资源引用 `{id, uuid}`，框架按 uuid `with_children` 经 `material_query` 解析（microbackend 模式命中 `/api/v1/edge/material/query`，同一 inventory 库）。**扣减申请这一步在动作之外，正是本提案要补的命令。**
- 现有账本无此语义：`reserve/consume` 是 `(workflow_id, node_id, attempt)` 幂等键作用域（`service.py:557/697`）；`register_instance` 建实例但不扣 lot 数量（`service.py:467`）；`adjust_lot` 是审计纠偏（绝对值置位）。
- 命令机制可直接复用：`COMMAND_HANDLERS` 分发 + 单 SQLite 事务 claim + `processed_command` 回放（`commands.py:325-390`）；信封为 pydantic 判别联合、`extra="forbid"` 严格解析（`schemas.py:241-361`）。

## 2. 命令契约

三个命令均走既有信封（`InventoryCommandBase`）：

| 信封字段 | 类型 | 说明 |
|---|---|---|
| `command_id` | NonEmptyString | 前端生成 UUID；重试复用同值 → 幂等回放（`replayed: true`） |
| `type` | Literal | 见各命令 |
| `payload` | object | 见各命令 |
| `expected_version` | int ≥0，可选 | 指定 `lot_id` 时校验该 lot 的 aggregate version；FIFO 模式（不指定 lot）**不传**（多 lot 无单一版本可校验） |
| `warehouse_zone_id` | str，默认 "" | 沿用现有语义 |
| `actor` | str | REST 路径被服务端覆写为 `edge:local-api`（`api.py:73`），前端不必传 |

响应统一为既有 `InventoryCommandResult`：`{"command_id", "status": "completed"|"rejected", "result"|{"error","error_code"}, "replayed"?}`。HTTP 恒 200（仅 `version_conflict` 409，沿用现状）。

### 2.1 `inventory.deduct`（对应 unilabos_deduct_resource）

语义：从库存扣减数量**并实例化**一个物料（决策点 A 默认「是」——`apply_deduct_resource` 要求入参物料带 `unilabos_uuid` 且可经 material_query 反查，不实例化则下游动作无物可引）。同一事务内完成：FIFO 或指定 lot 扣量（`d_total=-qty, d_available=-qty`）→ `register_instance`（复用既有路径，含 site 物化与 `material.type` 推导）→ 账本/outbox 事件。

**payload：**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `template_id` | NonEmptyString | ✅ | 资源模板 uuid（前端从 `GET /api/v1/inventory/templates` 选择） |
| `lot_id` | NonEmptyString | ❌ | 指定批次；缺省 FIFO（复用 `_tx_candidate_lots`：created_at 升序、跳过 quarantined） |
| `quantity` | PositiveQuantity | ✅ | 扣减量（>0，strict float） |
| `unit` | str | ❌ | 单位，仅作校验/审计回显；与 lot.unit 不一致时 reject（`bad_payload`） |
| `barcode` | NonEmptyString | ❌ | 给新实例贴码；active 实例内重复 → `duplicate_barcode` |
| `operator` | str | ❌ | 操作人展示名（决策点 G 默认「带」：REST actor 被固定为 `edge:local-api`，人的归属只能走 payload，进 ledger payload 审计） |
| `reason` | str | ❌ | 扣减事由，进事件 payload |

**result（completed 时）：**

| 字段 | 形状 | 说明 |
|---|---|---|
| `deducted` | `{"template_id","lot_ids":{lot_id: qty},"quantity","unit"}` | FIFO 可能跨多 lot，逐 lot 记账 |
| `instance` | 既有 material_instance 行形状（`edge_uuid`/`lot_id`/`template_id`/`status:"warehouse"`/`version`…） | 复用 `register_instance` 返回 |
| `resource_ref` | `{"id": <实例名>, "uuid": <edge_uuid>}` | **前端直接写回 action goal 的 dict 资源引用形态**（`placeholder_type.py:28-32` 的 ResourceSlotRawInput dict 形） |
| `lots` | 扣减后各 lot 行形状列表 | 供前端刷新余量显示 |

### 2.2 `inventory.deduct_reagent`（对应 unilabos_deduct_reagent）

语义：**仅扣 lot 数量，不实例化**（决策点 B 默认「否」，链路证据见 §3.②）。同一事务内：扣量（同上双减）→ 账本/outbox 事件。

**payload：** 同 2.1 去掉 `barcode`，另加：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `substance_name` | NonEmptyString | ❌ | 物质名回显；缺省取模板 name |
| `is_solid` | bool | ❌ | 默认 false（液体）；决定前端写回 goal 时的单位语义（ul/ug，`set_substance` 只认这两种） |

**result（completed 时）：**

| 字段 | 形状 | 说明 |
|---|---|---|
| `deducted` | 同 2.1 | |
| `substance` | `{"name","amount","unit","is_solid"}` | **前端据此写回 goal 的 `substance_names[]` / `amounts[]` / `is_solid[]` 数组元素** |
| `lots` | 同 2.1 | |

### 2.3 `inventory.deduct_revert`（撤销，决策点 D）

语义：对一次 completed 的 deduct/deduct_reagent 做**补偿回补**，不做硬删除。同一事务内：按原命令记账逐 lot 回补（`d_total=+qty, d_available=+qty`）→ 若原命令产生实例且实例仍处 `warehouse` 状态，转 `discarded`（复用既有终态迁移）→ 事件。实例已 `reserved/bench`（被工作流引用或已上台）→ reject `command_rejected`，提示先走 discard 链路。

**payload：**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `revert_of` | NonEmptyString | ✅ | 原扣减 command_id；查 `processed_command`，非 completed 的 deduct 类命令 → `not_found`/`command_rejected` |
| `reason` | str | ❌ | 撤销事由 |
| `operator` | str | ❌ | 同 2.1 |

幂等：同一 `revert_of` 的第二次 revert（不同 command_id）→ reject `command_rejected`（"already reverted"，靠 ledger 关联判定）；相同 command_id 重试 → 正常回放。

**result：** `{"reverted": {"revert_of", "lot_ids": {...}}, "instance_discarded": bool, "lots": [...]}`。

### 2.4 错误码与事件命名（决策点 E）

错误码全部复用既有 `InventoryError` 家族（`domain.py:29-68`）+ 信封层：

| error_code | 触发 |
|---|---|
| `validation_error` | 信封/payload 严格解析失败（pydantic，`extra="forbid"`） |
| `bad_payload` | handler 内参数语义错误（如 unit 不一致） |
| `insufficient_stock` | 可用量不足（FIFO 汇总后仍短缺，报短缺量） |
| `not_found` | template/lot/原命令不存在 |
| `duplicate_barcode` | barcode 在 active 实例中重复 |
| `version_conflict` | `expected_version` 过期（HTTP 409） |
| `command_rejected` | 撤销前置条件不满足等状态机拒绝 |

outbox 事件沿用 `聚合.动词` 命名（对照既有 `lot.reserved/lot.consumed/instance.registered`）：

| event_type | aggregate | payload 要点 |
|---|---|---|
| `lot.deducted` | lot | `{"quantity","purpose":"resource"\|"reagent","template_id","operator","reason","quantity_total","quantity_available"}`；`causation_id`=command_id |
| `lot.deduct_reverted` | lot | `{"quantity","revert_of","reason",...}` |
| （复用）`instance.registered` | instance | payload 加 `"origin":"deduct"`（payload 是自由 JSON，云端按 event_id 去重、不校验 payload 形状，无破坏） |
| （复用）`instance.discarded` | instance | revert 分支 |

## 3. 账本语义三个分歧点的默认选择

### ① 与 reservation 的关系 —— 默认：独立命令，不隐式建 reservation

- **理由（一句话）**：reservation 的幂等键是 `(workflow_id, node_id, attempt)`（`service.py:568`），交互式扣减发生在编排期、没有这三元组，硬造合成键会污染预留表并让「pending 预留」监控失真。
- **账本一致性**：直接双减与 `consume_reservation` 的终态完全一致（`total/available` 同减、不变量 `available+reserved<=total` 保持），只是跳过中间 reserved 态——账本审计靠 `lot.deducted` 事件区分来源。
- **备选**：命令内部原子地「建 reservation → 立即 consume」，换取账本事件形态统一；代价是两倍事件量 + 合成 workflow_id 语义污染。不推荐。

### ② deduct_reagent 是否实例化 —— 默认：仅扣量，不实例化

- **链路证据**：`set_substance`（`host_node.py:3098-3132`）经 `apply_substances` 把 (名称, 量, ug/ul) 直接写到**目标物料**的 PLR tracker 上再整树 `update_resource`——被扣的试剂份量从未作为独立物料实体存在，落库瞬间就变成目标物料的内容物。若实例化，会产生一个无父、无位点、永不 deploy 的孤儿实例。
- **前端写回**：靠 result.substance 填 goal 的 `substance_names/amounts/is_solid` 数组（见 §4）。
- **备选**：实例化为「分装份」并要求后续挂载——适合未来「预分装试剂瓶」场景，届时用 `inventory.deduct`（本就实例化）即可覆盖，无需现在为 reagent 造实例。

### ③ 可否撤销 —— 默认：补偿命令 + 审计关联字段，不做硬删除

- **理由（一句话）**：账本与 outbox 是 append-only（云端按 event_id 去重、cursor 只前进，`sync.py:1-11`），硬删除会造成 Edge/云账本永久分叉；补偿命令保持事件流单调且审计链完整（`revert_of` ↔ 原 command_id 双向可查）。
- **形状**：专用 `inventory.deduct_revert`（§2.3），而非直接复用 `material.adjust`——adjust 是「绝对值置位」的纠偏语义，无法原子地同时回补数量 + 处置实例 + 建立关联。
- **备选**：复用 `inventory.inbound`（回补量）+ `material.discard`（处置实例）两命令组合；缺原子性与关联字段，仅作为不新增命令类型时的降级路径。

## 4. placeholder 渲染联动（前端交互流）

前置：前端经 `GET /api/v1/devices/{id}/actions/{name}/schema` 拿到 `placeholder_keys`（运行时/注册表两路径已一致，892dda0e），按值路由控件。

**`unilabos_deduct_resource`（如 `apply_deduct_resource.resource`）：**

1. 控件加载模板列表 `GET /api/v1/inventory/templates`；选定后可选加载批次（`GET /api/v1/inventory/lots`，前端按 `template_id` 过滤；如需服务端过滤参数为后续小改进，不阻塞本提案）。
2. 用户填数量/单位 → 前端生成 `command_id`（UUID v4）→ `POST /api/v1/inventory/commands`（type=`inventory.deduct`）。
3. `status=completed` → 把 `result.resource_ref`（`{"id","uuid"}` dict）**原样写入节点参数 `goal.resource`**——这正是 `ResourceSlotRawInput` 的 dict 资源引用形态，运行时框架 send_goal 按 uuid `with_children` 经 material_query（microbackend → `/api/v1/edge/material/query`，同库）解析为 PLR 实例，`apply_deduct_resource` 的 `unilabos_uuid` 校验（`host_node.py:3019`）天然通过。
4. `status=rejected` → 按 §2.4 error_code 提示（`insufficient_stock` 显示短缺量）；网络超时重试**必须复用同一 command_id**（幂等回放不二次扣减）。
5. 控件旁展示扣减结果（实例名 + barcode + 余量），支持「撤销」按钮 → `inventory.deduct_revert`。

**`unilabos_deduct_reagent`（如 `set_substance.resource`）：**

1. 同上选模板/批次/填量，另有固液开关（决定 ug/ul）。
2. `completed` → 用 `result.substance` 追加 goal 的 `substance_names[]` / `amounts[]` / `is_solid[]` 数组元素；`goal.resource`（内容物写到哪个目标物料）**仍走普通节点选择器**（`unilabos_nodes` 语义）——扣减控件只负责「从哪扣多少」，不产生资源引用。
3. 多试剂 = 多次扣减命令（各自 command_id），数组按序追加。

## 5. 与云端 backend 的同步边界

- **最终一致**：`lot.deducted` 等事件进既有 outbox，OutboxWorker 批量 `POST /api/v1/edge/sync/events`，云端按 `(edge_id, event_id)` 去重、`aggregate_version` 防乱序（`sync.py:3-9`）。event_type 是自由文本、信封形状不变，云端无需为本提案改接收面（消费新事件类型做云侧账本投影是云端自己的迭代节奏）。
- **`material_source=backend` 模式 —— 默认：命令不可用（决策点 F）**。
  - 理由（一句话）：该模式下物料权威在云端，Edge 本地扣减会造成双写分歧且无云端扣减 API 可透传（前端同伴已确认不存在）。
  - 行为：backend 模式部署本就不挂 Edge inventory 路由（`should_start_embedded_material_service` 要求 material_source ∈ {microbackend, auto}，`main.py:335-339`），前端请求 404；挂了库但 material_source=backend 的混合配置属错配，handler 不做特判。
  - **前端探测（已实现，冻结契约）**：`GET /api/v1/inventory/health` 已带只读字段 `material_source`（枚举 `microbackend | backend | auto`，启动期归一化后的运行时值；别名与未知值端点内兜底归一）。判定规则：**404/不可达 → 扣减控件禁用**（backend 模式或库存集成关闭）；**200 且 `material_source == "backend"` → 禁用 + tooltip**（错配部署防御）；**其余（microbackend/auto）→ 启用**。示例响应：`{"status":"ok","edge_id":"edge-1","lab_id":"lab-1","material_source":"microbackend"}`。刻意不提供 `material_source_effective`：auto 的实际命中源逐次查询才决定（`HTTPClient.material_query` 本地未命中回退 backend），无单一运行时值；且 auto 下 Edge 账本对写路径仍是权威，扣减可用性判定不需要它。
  - 备选：Edge 收单转发云端——无目标 API，不可行；云端补扣减 API 后由前端直连——那是云端产品决策，不在本提案范围。

## 6. 拍板后实施清单（供排期，非本次交付）

1. `schemas.py`：+3 个 payload WireModel、+3 个 Command 类型并入判别联合。
2. `service.py`：`deduct()` / `deduct_reagent()` / `deduct_revert()` 三个领域方法（复用 `_tx_candidate_lots` / `_tx_update_lot_quantities` / `register_instance` / `_emit`）。
3. `commands.py`：+3 个 handler 注册进 `COMMAND_HANDLERS`。
4. 契约测试：幂等回放、FIFO 跨 lot、短缺拒绝、unit 不一致、barcode 冲突、revert 前置条件、事件 payload 形状（对照 `tests/app/test_inventory_commands.py` 既有风格）。
5. 前端：两个 placeholder 控件按 §4 command builder 模式接入。
