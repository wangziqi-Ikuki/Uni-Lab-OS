# UniLabOS Agent Lab：4 分钟 Demo 脚本

## 演示前检查（不计时）

1. 打开完整 Demo：<https://fdbf2c5628bd5c.lhr.life>。
2. 确认连接栏使用页面同源地址，健康状态为在线、Scheduler ready。
3. 确认 HostLink 页有 `goai_host` 和一个包含 `MockPump1` 的在线 Slave。
4. 打开右上角闪光图标“Agent Lab”，Provider 显示 `openai_compatible / deepseek-v4-flash`。
5. 保留 `evidence/live-agent-loop.json` 作为网络或模型故障时的离线证据。

## 0:00–0:35｜先讲研究问题，不先讲聊天框

“我们研究的不是通用聊天助手，而是异构自动化实验室里的一个尚未结构化问题：在设备、驱动、
状态和网络都可能变化时，Agent 能否只靠真实 schema、遥测和回执，在安全边界内识别稳定操作
窗口，并把异常和负结果留下来。当前最小切片是一台 Slave 虚拟泵，随后用于多设备和真实泵。”

画面：设备/组网页。指出浏览器只连 Host，Slave 不直接暴露数据库。

## 0:35–1:25｜观察真实环境

向 Agent 输入：

> 请先检查当前 Host、Scheduler、HostLink Slave 和在线设备；读取 MockPump1 的
> set_position 动作 schema、默认值、handle 和当前设备状态。不要执行任何动作。

讲解重点：Agent 自动使用 `inspect_environment`、`list_device_actions`、
`get_action_schema`；只读工具可自动执行，答案来自实时 Host，不是模型编造。

## 1:25–2:20｜提出实验点，证明不能绕过审批

继续输入：

> 提出把 MockPump1 设到 4.0 mL、max_velocity=5.0 mL/s 的动作，workflow_id 使用
> goai-live-demo-40。必须调用 invoke_device_action，并等待人工审批。

画面应该出现 `awaiting_approval` 卡片。先不要点批准，切到 Workflow 页说明 Scheduler 中还没有
这个动作。然后返回侧栏，解释 HTTP/模型文本不代表执行。

## 2:20–3:05｜批准后走完整 Host/Slave 链路

点击批准，理由填“GOAI 现场 Demo：操作员批准虚拟设备动作”。等待工具终态 `succeeded`，再查看：

- Scheduler Workflow/Job 完成；
- `MockPump1.position/current_volume=4.0`；
- HostLink Slave 仍在线；
- 会话中保留参数、批准理由、真实回执和时间戳。

口述链路：OpenLab → Host Agent API → 人工审批 → Host Scheduler → HostNode → ROS Action →
Slave 虚拟泵 → feedback/result → Host SQLite/SSE → 页面。

## 3:05–3:40｜多步 Workflow 与 handle

展示进程级 E2E 证据：前一个动作返回 `final_position=7.5`，通过 UUID handle 覆盖第二动作原始
哨兵值 `1.0`，第二动作最终也到 7.5；Host 历史包含两个成功 Job。这证明实验反馈可进入下一轮
动作参数，而不是两次无关调用。

## 3:40–4:00｜可检查边界和下一步

点击“导出”下载会话 JSON。说明：无任意 shell/HTTP；设备动作、Workflow、取消和驱动写入均需
审批；模型可替换为本地 fallback。下一步运行固定网格、受约束随机和 Agent 自适应三组，并做
断连、超时、越界与真实泵复测；失败同样作为发现信号。

## 故障降级

- **公网隧道失效**：打开稳定 Pages 展示 UI，同时播放/展示已导出的 JSON；不要声称现场在线。
- **DeepSeek 超时**：使用已有会话，或不配置 Provider 启动 `local_explorer`，工具与审批链路不变。
- **Slave 离线**：把它当作预设异常演示，要求 Agent 识别离线并拒绝宣称动作完成。
- **动作超时**：展示 Scheduler 终态和审计日志，强调失败被记录而非被聊天文本掩盖。
