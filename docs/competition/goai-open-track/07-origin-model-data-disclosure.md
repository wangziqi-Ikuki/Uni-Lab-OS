# 项目来源、模型、数据和许可证披露

## 已有项目与本次新增

本项目基于 Uni-Lab-OS 和 OpenLab 继续开发。Uni-Lab-OS 提供设备注册、Resource/Site、ROS2
设备节点和既有实验编排；OpenLab 提供 Vue/Vite 微前端和独立 Edge REST/SSE 协议包。

本次比赛分支新增/整合：

- Host 默认 Scheduler、HostLink Host/Slave 设备树和 Host 权威 SQLite；
- Material、Site（一级字段、稳定 UUID）、设备状态与工作流历史接口对齐；
- 可审计 Agent 会话、明确 allow-list 工具、原子审批和 JSON 导出；
- 驱动 AST 校验、受限目录写入和“不自动加载”安全边界；
- OpenLab 全局 Agent Lab 侧栏、协议客户端和审批 UI；
- UI payload → Host → ROS Action → Slave → feedback/result → SQLite/SSE 的进程级 E2E，
  包括 UUID handle 传参；
- DeepSeek 在线 Provider 和无外部模型时的 `local_explorer` fallback。

原有 ROS Action 组网能力被保留；Agent 不通过微后端旁路 HostNode。未来纯 Python HostLink
执行器可作为相同上层协议下的替换实现。

## 闭源模型/商业 API

当前在线 Demo 使用 DeepSeek OpenAI-compatible Chat Completions 接口，模型标识
`deepseek-v4-flash`，关闭 thinking 模式以保持工具子轮次协议稳定。

- **调用环节**：自然语言理解、只读环境工具选择、实验动作/Workflow/驱动提议；
- **不负责**：安全授权、schema 校验、Scheduler 执行、设备通信和成功判定；
- **权限**：API key 只存在 Host 进程环境，模型和浏览器都不获得数据库或设备网络凭据；
- **费用假设**：按 Provider 实际 token 单价计费；复赛需记录每个 campaign 的 token 和费用；
- **替代性**：可换任意兼容 Provider，或使用本地 `local_explorer` 验证工具/审批/控制链路；
- **迁移成本**：更换兼容模型通常只改 base URL/model/key；策略质量需重新跑同一固定基线；
- **复现影响**：闭源权重和服务版本不能由项目冻结，因此不把模型文字当实验事实，并公开工具
  输入输出、模型标识、参数、审批和物理回执。科学比较需同时保留确定性随机/网格参照。

任何 API key、访问 token、原始数据库和机器环境变量均不进入仓库或提交包。

## 数据来源与授权状态

- 当前证据来自项目自带 `MockPump1` 虚拟设备和本地运行产生的调度/遥测日志；
- 脱敏证据仅保留研究所需的设备别名、参数、状态、耗时和提交 SHA，不含用户名、主机名、路径和密钥；
- 后续真实设备数据由参赛团队自有/获授权设备产生，提交前需补设备型号、标定方式、数据授权和脱敏；
- 官方手册、视频和分享材料仅用于理解赛题和引用，不在仓库中重新分发完整受版权保护内容。

## 开源与许可证边界

Uni-Lab-OS 框架按仓库许可证发布；部分设备驱动可能使用单独的专有许可证，不随比赛公开包
重新分发。比赛计划公开新增框架、协议、虚拟设备、测试、脱敏日志和分析脚本；真实设备厂商 SDK、
专有驱动、凭据和实验室私有数据只提供等价可验证接口或脱敏结果。正式发布前以各仓库 LICENSE
和文件头为准，生成第三方依赖清单并逐项核对。
