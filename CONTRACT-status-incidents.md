# 状态联锁（Status Incident）：前端接入契约【冻结版】

> 冻结时间：2026-08-13
> 冻结范围：本文件全部字段、路径、事件名、枚举值、错误码语义。
> 顶层名字（路径 `/api/v1/status-incidents`、snapshot 键 `active_status_incidents` /
> `scheduler_holds`、SSE 事件类型前缀 `status_incident_*`）已对外承诺，不可再改。
> 实现若必须偏离本文件，须更新本文件并在交付报告顶部醒目标注变更点。

本契约与既有动作异常决策契约
（`docs/developer_guide/action_error_decision_frontend.md`）同风格：REST 提供权威
快照与命令入口，SSE 只提供实时增量；前端不维护调度权威、不直接调用设备。复用同一
`/api/v1` Router 与四通道 MonitorBus（本机制新增第五通道 `status`）。

**status 联锁与 action 异常决策是两套独立机制**：action 异常决策针对「一次 job 执行
失败后怎么办」；status 联锁针对「设备自发上报的状态值进入告警 → 暂停调度新下发 →
人工/自动恢复 → 释放」。二者面板可以复用交互模式，但数据互不混用。

## 1. 职责边界

| 组件 | 职责 |
|---|---|
| 设备节点 | 周期性发布 status（`@topic_config` 属性）；不感知联锁 |
| HostNode | 按注册表 `status_policy` 判断告警（edge trigger + debounce + 去重 + cooldown）；创建/持有 StatusIncident；执行注册表白名单内恢复动作（有限重试） |
| EdgeScheduler | 按 hold token 暂停**新任务下发**；全部 hold 释放才恢复 |
| Host 微后端 | 为本地前端提供快照、SSE 与决策提交接口 |
| 前端 | 展示 Host 返回的 `options` 并提交 `option.action`；**不能自行拼装动作**（红线，与 error-decision 同语义）；不判定 incident 终态 |

关键语义（冻结）：

- 「暂停新任务下发」与「停止正在运行的设备动作」**分开**；默认只暂停新下发
  （`hold.running = "continue"`），正在运行的 job 不被打断。
- 多个 incident 各持一个 hold token；**全部释放**调度才完全恢复。
- 持续处于告警值**不会**循环创建 incident（edge trigger + 去重 + debounce + cooldown）。
- 自动恢复动作只能执行注册表 `status_policy.recovery_action` 白名单里声明的动作。
- 决策超时的默认行为冻结为 `hold`（保持暂停），**绝不默认继续**。

## 2. REST：GET /api/v1/status-incidents

### Query 参数

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `device_id` | string | ""（不过滤） | 只看某设备的 incident |
| `include_terminal` | bool | `false` | `true` 时附带最近的终态 incident（有界环形缓冲，最多 100 条，新→旧） |

### 响应（200）

```json
{
  "host_ready": true,
  "incidents": [ { ...StatusIncident 完整对象，见 §4... } ],
  "holds": [ { ...SchedulerHold 完整对象，见 §5... } ]
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `host_ready` | bool | HostNode 是否已初始化。`false` 时 `incidents`/`holds` 必为空数组 |
| `incidents` | StatusIncident[] | 默认只含非终态；`include_terminal=true` 时追加终态条目 |
| `holds` | SchedulerHold[] | 当前**未释放**的调度 hold（终态 incident 的 hold 不出现） |

### Host 不可用语义（本次冻结的明确答案）

之前评审指出「GET 返回空列表 / POST 404 / 文档 503」三种口径不一致，冻结如下：

- **503**：微后端/调度器本身未装配（router 无 backend）。GET 与 POST 一致返回 503，
  `detail = "edge execution backend not enabled"`。前端视为服务未启动，整面板置灰。
- **GET 200 + `host_ready: false` + 空数组**：微后端已装配但 HostNode 尚未就绪
  （启动早期）。前端展示"Host 启动中"，轮询或等 SSE。
- **POST 503**：微后端已装配但 HostNode 尚未就绪时提交决策，返回 503，
  `detail = "host node not ready"`（可重试）。
- **POST 404**：incident 不存在、已终态、或已被他人处理（见 §3）。

## 3. REST：POST /api/v1/status-incidents/{incident_id}

### 请求 body

```json
{
  "action": "execute_recovery",
  "reason": "operator confirmed"
}
```

| 字段 | 类型 | 必需 | 说明 |
|---|---|---|---|
| `action` | string | 是* | 必须等于该 incident 当前 `options[].action` 之一。**前端只能选 Host 返回的 options，不能自行拼装动作**（红线） |
| `option` | object | 否* | 与 error-decision 相同的替代形态：直接回传选中的 option 对象，Host 取其 `action` 字段。`action` 与 `option` 至少给一个；同时给时以 `action` 为准 |
| `reason` | string | 否 | 审计说明，默认 `""` |

`action` 的合法值域即 §4.3 的 option action 枚举：`execute_recovery` / `resume`。
不存在 `result` 字段（status 联锁没有"人工替代结果"语义）。

### 成功响应（200）

与 error-decision 一致，`delivered` 只表示 Host 已接受选择，不表示恢复已成功：

```json
{
  "incident_id": "9c2f4a1e-77aa-4a7d-9c33-0e2b8f6d1a55",
  "status": "delivered",
  "state": "recovering"
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `incident_id` | string | 回显路径参数 |
| `status` | string | 恒为 `"delivered"` |
| `state` | string | 决策受理后 incident 的新状态：`execute_recovery → "recovering"`；`resume → "resolved"` |

### 错误码（冻结）

| 码 | 场景 | 前端动作 |
|---|---|---|
| `404` | incident 不存在 / 已终态（resolved、cleared）/ ID 拼错 | 重新 GET 列表收敛；若已消失则关闭弹窗 |
| `409` | incident 存在但已有决策在执行（state=recovering，恢复动作 in flight） | 禁用按钮，等 SSE 或轮询 |
| `422` | `action` 不在该 incident 当前 `options` 中（或 body 两字段都缺） | 前端 bug；重新 GET 拿最新 options |
| `503` | 微后端未装配，或 HostNode 未就绪 | 可重试 |

第一次合法决策获胜；并发提交的后到者收到 `409`（recovering 中）或 `404`（已终态）。

## 4. StatusIncident 对象（GET 元素 = SSE `status_incident_required` payload）

```json
{
  "incident_id": "9c2f4a1e-77aa-4a7d-9c33-0e2b8f6d1a55",
  "policy_id": "over_temperature",
  "device_id": "heater-1",
  "property_name": "status",
  "observed_value": "ALARM",
  "when": {"eq": "ALARM"},
  "clear_when": {"eq": "OK"},
  "state": "awaiting_decision",
  "scope": "device",
  "mode": "interlock",
  "hold": {"new_dispatch": true, "running": "continue"},
  "hold_token": "1f0c2b3a-8d4e-4f5a-9b6c-7d8e9f0a1b2c",
  "message": "heater-1.status = ALARM (policy over_temperature)",
  "options": [
    {
      "action": "execute_recovery",
      "label": "执行恢复动作",
      "description": "复位加热器报警后自动确认状态恢复",
      "recovery_action": {
        "device_id": "heater-1",
        "action_name": "reset_alarm",
        "params": {}
      }
    },
    {
      "action": "resume",
      "label": "人工确认并恢复调度",
      "description": "现场已处理，直接释放 hold；status 仍告警时会按冷却期重新触发"
    }
  ],
  "retry": {"max_attempts": 3, "backoff_seconds": 5.0, "attempts_used": 0},
  "decision_timeout_seconds": 300.0,
  "default_on_timeout": "hold",
  "created_at": 1786440000.0,
  "updated_at": 1786440000.0,
  "expires_at": null,
  "require_confirmation": true
}
```

### 4.1 字段规范

| 字段 | 类型 | 必需 | 说明 |
|---|---|---:|---|
| `incident_id` | string (uuid4) | 是 | 唯一键；POST 路径参数；UI 以它去重（同 error-decision 的 `decision_id` 语义） |
| `policy_id` | string | 是 | 注册表 `status_policy.policy_id` |
| `device_id` | string | 是 | 上报 status 的设备 |
| `property_name` | string | 是 | 触发的状态属性名 |
| `observed_value` | string\|number\|bool | 是 | 触发时刻观测到的值 |
| `when` | Condition | 是 | 触发条件（只读展示） |
| `clear_when` | Condition | 是 | 恢复条件（只读展示；注册表未声明时 = `when` 的否定，Host 已算好下发） |
| `state` | string | 是 | 状态机枚举，见 §4.2 |
| `scope` | `"device"` \| `"global"` | 是 | hold 作用域：`device` 只暂停该设备的新下发；`global` 暂停全部新下发 |
| `mode` | `"interlock"` \| `"notify"` | 是 | `interlock` 创建 hold；`notify` 只发 incident 与事件、不 hold（此时 `hold_token` 为 `""`，不出现在 `holds`） |
| `hold` | object | 是 | `{"new_dispatch": bool, "running": "continue"}`。`running` 冻结只有 `"continue"` 一个值（不打断在跑动作） |
| `hold_token` | string | 是 | 关联 SchedulerHold；`mode=notify` 时为空串 |
| `message` | string | 是 | 面向用户的一行摘要 |
| `options` | Option[] | 是 | Host 计算的唯一合法选择集合，见 §4.3 |
| `retry` | object | 是 | `{"max_attempts": int, "backoff_seconds": float, "attempts_used": int}`；恢复动作的有限重试预算与已用次数 |
| `decision_timeout_seconds` | float | 是 | 决策提醒周期（秒） |
| `default_on_timeout` | string | 是 | 冻结恒为 `"hold"`：超时保持暂停，Host 不自动执行任何动作 |
| `created_at` / `updated_at` | float (Unix 秒) | 是 | 创建/最近变化时间 |
| `expires_at` | float\|null | 是 | 恒为 `null`（`default_on_timeout=hold` 无自动终态）。字段保留，前端按 null 处理即可 |
| `require_confirmation` | bool | 是 | 恒为 `true` |

`Condition` 结构（`when` / `clear_when` 共用）：单键对象，键为运算符，值为比较对象：

| 运算符 | 值类型 | 语义 |
|---|---|---|
| `eq` / `ne` | scalar | 等于 / 不等于 |
| `in` | scalar[] | 属于集合 |
| `gt` / `gte` / `lt` / `lte` | number | 数值比较 |

### 4.2 状态机（完整枚举，冻结）

```text
                      status 命中 when（edge + debounce + 去重 + cooldown）
                                        │
                                        ▼
                              ┌── awaiting_decision ──┐
     POST execute_recovery →  │                       │ ← 恢复动作失败且重试未耗尽/耗尽
                              ▼                       │   （attempts_used++，回到等待）
                          recovering ─────────────────┘
                              │
              恢复动作成功且 clear_when 满足
                              ▼
                          resolved（终态）

  awaiting_decision ── POST resume ──────────────────────► resolved（终态）
  awaiting_decision / recovering ── status 自行满足 clear_when ──► cleared（终态）
```

| 状态 | 终态 | 含义 | hold |
|---|---:|---|---|
| `awaiting_decision` | 否 | incident 已创建、hold 已生效，等前端决策；决策超时后停留在本态（`default_on_timeout=hold`），Host 周期性重发 `status_incident_required` 提醒 | 持有 |
| `recovering` | 否 | `execute_recovery` 已受理，Host 正在执行白名单恢复动作（含 backoff 重试）。此期间 POST 返回 409 | 持有 |
| `resolved` | **是** | 决策驱动的收尾：恢复动作成功且 `clear_when` 满足，或操作员 `resume` 强制放行 | 已释放 |
| `cleared` | **是** | status 未经决策自行恢复（满足 `clear_when`），Host 自动关闭 | 已释放 |

迁移规则补充：

- `recovering` 中恢复动作失败：`attempts_used += 1`，回到 `awaiting_decision` 并重发
  `status_incident_required`（同 `incident_id`，upsert）；`attempts_used >= max_attempts`
  后 `options` 中不再出现 `execute_recovery`（与 error-decision"重试耗尽隐藏 retry"同语义），
  只剩 `resume`。
- 终态 incident 立即释放其 hold token，且**不可再迁移**；同一 policy×device 再次告警
  须经 cooldown 后生成**新的** `incident_id`。
- 没有 `pending` 状态：debounce 在 incident 创建前发生，前端永远看不到 debounce 中间态。

### 4.3 Option 结构与红线

```json
{
  "action": "execute_recovery",
  "label": "执行恢复动作",
  "description": "可选说明",
  "recovery_action": {"device_id": "heater-1", "action_name": "reset_alarm", "params": {}}
}
```

| 字段 | 类型 | 必需 | 说明 |
|---|---|---:|---|
| `action` | `"execute_recovery"` \| `"resume"` | 是 | 稳定值，POST 时原样提交 |
| `label` | string | 是 | 展示文案 |
| `description` | string | 否 | 展示说明 |
| `recovery_action` | object | 否 | 仅 `execute_recovery` 携带；`{"device_id": string, "action_name": string, "params": object}`。**只读说明**——由 Host 通过 ActionClient 执行，浏览器不得调用其中的设备动作或修改参数（与 error-decision `fallback_action` 同语义） |

红线（与 error-decision 完全一致）：**前端只能提交 Host 返回的 `options[].action`，
不能自行拼装/扩展动作**；最终合法性由 Host 再校验（不在 options → 422）。
`execute_recovery` 只在注册表声明了 `recovery_action` 且重试未耗尽时出现；
`resume` 恒出现。

## 5. SchedulerHold 对象（snapshot `scheduler_holds` / GET `holds` 元素）

```json
{
  "hold_token": "1f0c2b3a-8d4e-4f5a-9b6c-7d8e9f0a1b2c",
  "incident_id": "9c2f4a1e-77aa-4a7d-9c33-0e2b8f6d1a55",
  "policy_id": "over_temperature",
  "device_id": "heater-1",
  "property_name": "status",
  "scope": "device",
  "reason": "heater-1.status = ALARM (policy over_temperature)",
  "created_at": 1786440000.0
}
```

| 字段 | 类型 | 必需 | 说明 |
|---|---|---:|---|
| `hold_token` | string (uuid4) | 是 | hold 唯一键 |
| `incident_id` | string | 是 | 来源 incident（1 hold : 1 incident） |
| `policy_id` | string | 是 | 来源策略，「谁在压着调度」的展示主键 |
| `device_id` | string | 是 | 告警设备 |
| `property_name` | string | 是 | 告警属性 |
| `scope` | `"device"` \| `"global"` | 是 | **实际支持的完整枚举就这两个**（没有 site/workflow 级）。`device`：只暂停对该 `device_id` 的新任务下发；`global`：暂停所有新任务下发 |
| `reason` | string | 是 | 展示文案（同 incident.message） |
| `created_at` | float | 是 | Unix 秒 |

释放条件（冻结）：hold 的生命周期与其 incident 严格绑定——incident 进入终态
（`resolved` 或 `cleared`）的**同一时刻**释放，无独立释放接口、无超时自动释放。
活跃列表（snapshot / GET）只含未释放 hold，释放即从列表消失；前端通过
`status_incident_resolved` / `status_incident_cleared` 事件里的 `hold_token`
做增量移除。正在运行的 job 不受 hold 影响，跑完为止。

## 6. Snapshot（GET /api/v1/monitor/snapshot 新增键）

在既有 snapshot 结构上**新增**两个顶层键（其余键不变）：

```json
{
  "now": 1786440010.0,
  "host_ready": true,
  "pending_error_decisions": [],
  "active_status_incidents": [ { ...StatusIncident，同 §4... } ],
  "scheduler_holds": [ { ...SchedulerHold，同 §5... } ],
  "devices": {},
  "scheduler": {"workflow_states": {}, "inflight": 0, "reschedule_count": 0},
  "recent": {"material": [], "device": [], "action": [], "scheduler": [], "status": []}
}
```

- `active_status_incidents`：StatusIncident[]，只含非终态（等价于
  `GET /status-incidents` 默认视图的 `incidents`）。
- `scheduler_holds`：SchedulerHold[]，当前未释放 hold。
- `recent` 新增 `status` 通道（最近 40 条 status 通道事件），键集合从四通道变五通道。

## 7. SSE 事件流

连接（`status` 是 MonitorBus 新增的第五通道；帧格式与既有四通道完全一致）：

```text
GET /api/v1/monitor/events?channels=status&backlog=40
Accept: text/event-stream
```

```text
id: 42
event: status
data: {"seq":42,"ts":1786440000.0,"channel":"status","type":"status_incident_required","data":{...},"trace_id":"","span_id":""}
```

前端用 `addEventListener("status", ...)`（SSE 的 `event:` 字段是**通道名**，
事件类型在 `data.type` 里区分——与 error-decision 用 `action` 通道同规则）。
seq 去重/跳号重拉 snapshot 的规则与 error-decision 契约 §6 完全相同。

三个事件类型（名字冻结，照用不改）：

### 7.1 `status_incident_required`

`data` = §4 的完整 StatusIncident 对象。触发场景：① 首次创建；② 恢复动作失败
回到 `awaiting_decision`（`attempts_used`/`options` 已更新）；③ 决策超时周期提醒。
前端按 `incident_id` upsert（同 error-decision 按 `decision_id` upsert 的交互模式）。

### 7.2 `status_incident_resolved`

决策驱动的终态（`resolved`）。`data`：

```json
{
  "incident_id": "9c2f4a1e-77aa-4a7d-9c33-0e2b8f6d1a55",
  "policy_id": "over_temperature",
  "device_id": "heater-1",
  "property_name": "status",
  "state": "resolved",
  "selected_action": "execute_recovery",
  "reason": "operator confirmed",
  "hold_token": "1f0c2b3a-8d4e-4f5a-9b6c-7d8e9f0a1b2c",
  "resolved_at": 1786440042.0
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `incident_id` / `policy_id` / `device_id` / `property_name` | string | 同 incident |
| `state` | string | 恒 `"resolved"` |
| `selected_action` | `"execute_recovery"` \| `"resume"` | 促成终态的决策 |
| `reason` | string | POST body 里的 reason 透传 |
| `hold_token` | string | 已释放的 hold（`mode=notify` 时为空串） |
| `resolved_at` | float | Unix 秒 |

### 7.3 `status_incident_cleared`

status 自行恢复的终态（`cleared`，未经人工决策）。`data`：

```json
{
  "incident_id": "9c2f4a1e-77aa-4a7d-9c33-0e2b8f6d1a55",
  "policy_id": "over_temperature",
  "device_id": "heater-1",
  "property_name": "status",
  "state": "cleared",
  "observed_value": "OK",
  "hold_token": "1f0c2b3a-8d4e-4f5a-9b6c-7d8e9f0a1b2c",
  "cleared_at": 1786440042.0
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `state` | string | 恒 `"cleared"` |
| `observed_value` | scalar | 满足 `clear_when` 的恢复值 |
| `cleared_at` | float | Unix 秒 |
| 其余 | — | 同 §7.2 |

`resolved` 与 `cleared` 事件到达后，前端移除该 incident 的面板项与对应 hold 项。

## 8. TypeScript 类型（可直接采用）

```ts
type Scalar = string | number | boolean;

type Condition =
  | { eq: Scalar } | { ne: Scalar } | { in: Scalar[] }
  | { gt: number } | { gte: number } | { lt: number } | { lte: number };

type StatusIncidentOption = {
  action: "execute_recovery" | "resume";
  label: string;
  description?: string;
  recovery_action?: {
    device_id: string;
    action_name: string;
    params: Record<string, unknown>;
  };
};

type StatusIncidentState =
  | "awaiting_decision" | "recovering" | "resolved" | "cleared";

type StatusIncident = {
  incident_id: string;
  policy_id: string;
  device_id: string;
  property_name: string;
  observed_value: Scalar;
  when: Condition;
  clear_when: Condition;
  state: StatusIncidentState;
  scope: "device" | "global";
  mode: "interlock" | "notify";
  hold: { new_dispatch: boolean; running: "continue" };
  hold_token: string; // mode=notify 时为 ""
  message: string;
  options: StatusIncidentOption[];
  retry: { max_attempts: number; backoff_seconds: number; attempts_used: number };
  decision_timeout_seconds: number;
  default_on_timeout: "hold";
  created_at: number;
  updated_at: number;
  expires_at: null;
  require_confirmation: true;
};

type SchedulerHold = {
  hold_token: string;
  incident_id: string;
  policy_id: string;
  device_id: string;
  property_name: string;
  scope: "device" | "global";
  reason: string;
  created_at: number;
};

type StatusIncidentDecisionIn = {
  action?: "execute_recovery" | "resume"; // 与 option 二选一，同给以 action 为准
  option?: StatusIncidentOption;
  reason?: string;
};

type StatusMonitorEvent = {
  seq: number;
  ts: number;
  channel: "status";
  type:
    | "status_incident_required"   // data: StatusIncident
    | "status_incident_resolved"   // data: §7.2
    | "status_incident_cleared";   // data: §7.3
  data: Record<string, unknown>;
  trace_id: string;
  span_id: string;
};
```

## 9. 注册表声明（后端侧参考，前端无需实现）

```python
@topic_config(status_policy={
    "policy_id": "over_temperature",
    "when": {"eq": "ALARM"},
    "clear_when": {"eq": "OK"},          # 缺省 = when 的否定
    "debounce_seconds": 2.0,             # 缺省 0
    "cooldown_seconds": 30.0,            # 终态后再次触发的冷却期，缺省 60
    "scope": "device",                   # device / global，缺省 device
    "mode": "interlock",                 # interlock / notify，缺省 interlock
    "hold": {"new_dispatch": True, "running": "continue"},
    "recovery_action": {"device_id": "heater-1", "action": "reset_alarm", "params": {}},
    "retry": {"max_attempts": 3, "backoff_seconds": 5.0},
    "decision_timeout_seconds": 300.0,
    "default_on_timeout": "hold",        # 冻结仅允许 "hold"
})
@property
def status(self) -> str: ...
```

## 10. 前端不变量清单

1. `incident_id` 是面板项唯一键；`hold_token` 是 hold 列表项唯一键。
2. 只提交 Host 返回的 `options[].action`；`recovery_action` 只读展示。
3. POST `delivered` ≠ 恢复成功；`recovering` 期间禁用按钮等事件。
4. 倒计时归零只刷新（`default_on_timeout=hold`），前端不自行执行任何默认动作。
5. hold 的消失以 `status_incident_resolved/cleared` 事件或 snapshot 为准。
6. SSE seq 跳号 / 重连 / 页面恢复可见 → 重拉 snapshot（与 error-decision 相同）。
7. 同一 policy×device 恢复后再告警是**新** incident_id，不复用旧面板项。
