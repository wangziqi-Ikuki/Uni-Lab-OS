# Agent Lab：可审计 AI 实验侧栏

Agent Lab 将模型作为 Host 微后端的受控客户端接入。模型可以查询 Host/Slave、设备、
动作 schema、Material、Site 和 Workflow，也可以提出工作流、设备动作或驱动文件写入；
所有真实副作用都必须经人工批准，并沿用现有 Scheduler/HostNode/HostLink/ROS 执行链路。

## 配置模型

Host 支持 OpenAI-compatible `chat/completions` Provider。凭据只保存在 Host 环境变量，
不会发送到浏览器：

```bash
export UNILABOS_AGENT_BASE_URL=https://provider.example.com/v1
export UNILABOS_AGENT_MODEL=model-name
export UNILABOS_AGENT_API_KEY=your-key
unilab -g graph.json
```

可选变量：

- `UNILABOS_AGENT_TIMEOUT`：模型请求超时秒数，默认 `90`；
- `UNILABOS_AGENT_THINKING`：兼容 Provider 的 `enabled/disabled` 思考模式；DeepSeek
  默认使用 `disabled`，避免工具子轮次缺少 `reasoning_content`；
- `UNILABOS_AGENT_DB`：审计数据库，默认 `~/.unilabos/agent_lab.db`；
- `UNILABOS_AGENT_DRIVER_WORKSPACE`：允许写入驱动的根目录，默认工作目录下
  `agent_drivers`。

未配置 Provider 时自动使用 `local_explorer`。它不是通用大模型，但会走完全相同的
会话、工具、审批和持久化链路，适合离线演示和组网排障。

DeepSeek V4 可直接配置为：

```bash
export UNILABOS_AGENT_BASE_URL=https://api.deepseek.com
export UNILABOS_AGENT_MODEL=deepseek-v4-flash
export UNILABOS_AGENT_THINKING=disabled
```

## HTTP 接口

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/v1/agent/capabilities` | Provider、模型、工具与存储能力 |
| GET/POST | `/api/v1/agent/sessions` | 会话列表/创建 |
| GET | `/api/v1/agent/sessions/{uuid}` | 完整会话快照 |
| GET | `/api/v1/agent/sessions/{uuid}/export` | 导出可复现实验日志 |
| POST | `/api/v1/agent/sessions/{uuid}/messages` | 发送消息并运行工具循环 |
| POST | `/api/v1/agent/tool-calls/{uuid}/approve` | 批准并执行副作用 |
| POST | `/api/v1/agent/tool-calls/{uuid}/reject` | 拒绝且不执行 |

微前端仍只连接 Host 管理端 `:8002`，不直接连接模型或 Slave。开发服务器把同源
`/api` 代理到 Host，避免 CORS 和 HTTPS mixed-content 问题。

## 内置工具

只读工具自动执行：

- `inspect_environment`：Host、Slave、HostLink、设备、Scheduler 和库存摘要；
- `list_device_actions` / `get_action_schema`：真实动作和参数、handle、placeholder；
- `query_inventory`：模板、Material、Site、批次、实例和账本；
- `inspect_workflows` / `validate_workflow`：运行态和完整 DAG 校验；
- `validate_driver_code`：只做 Python AST 校验，不写文件。

必须审批的工具：

- `submit_workflow`、`invoke_device_action`、`cancel_workflow`；
- `write_driver_file`。

批准请求先把调用从 `awaiting_approval` 原子认领为 `running`，再执行副作用；重复批准
返回 `409`，不会重复控制设备。终态以工具的 `state/result` 为准，HTTP 受理或模型文本
都不能替代设备回执。

## 驱动安全边界

Agent 不提供任意 shell 或任意 HTTP。驱动文件名只能是简单的 `.py` basename，写入前
必须通过 AST 与大小校验，并使用临时文件 + `os.replace` 原子落盘。写入只表示源文件已
保存，不表示驱动已经加载；操作员仍需显式重启或使用 `--devices <目录>` 扫描。

## 可复现实验记录

每个会话持久化以下信息：

- 页面上下文和用户/模型消息；
- 工具名称、完整参数、风险等级；
- 审批理由、状态迁移和真实结果；
- 创建与完成时间。

侧栏的“导出”按钮下载稳定 JSON，可直接作为开放赛探索日志、失败分析和实验复现证据。
