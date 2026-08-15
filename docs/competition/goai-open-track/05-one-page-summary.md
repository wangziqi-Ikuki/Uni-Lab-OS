# UniLabOS Agent Lab
## 让科学 Agent 在真实实验设备上“先看清、再提议、经批准、用回执学习”

**问题。** 自驱动实验室的瓶颈不只在算法，而在真实设备：动作接口和约束不一致、Host/Slave
拓扑变化、状态与库存持续变化、失败反馈可能缺失。今天的操作窗口大多靠工程师逐台调试，结论
散落在驱动和日志中，难以复查、迁移或用于下一轮实验。

**研究问题。** Agent 能否仅依据标准动作 schema、实时遥测和设备回执，在人工安全边界与固定
实验预算内，识别不同设备/状态下稳定可执行的参数区域；并在窗口不可迁移时，诚实给出异常、
负结果或需要补充的接口信息？最小切片是泵的 `position × max_velocity × 初始容量/状态`。

**环境。** OpenLab 网页侧栏只连接 UniLabOS Host 微后端。Agent 可观察 Host/Slave、动作 schema、
UUID handle、Material/Site、Scheduler 和设备状态；可提出单动作、DAG 或受限驱动文件。所有副作用
必须人工审批，随后沿 Host Scheduler → HostNode → ROS Action → Slave 执行。模型没有任意 shell
或任意 HTTP，HTTP 受理和模型文字都不算成功，只有真实终态/遥测是实验事实。

**发现信号与参照。** 候选窗口需同时满足预注册的完成率、误差、P95 时间和零安全事件门槛。
异常包括 schema 合法但执行失败、结果与遥测矛盾、跨设备漂移；稳定负结果同样有效。对照包括
无干预、固定网格、受约束随机和 Agent 自适应，比较达标窗口覆盖率、到达边界的实验数、异常
检出率、耗时、材料和人工干预。

**当前证据。** DeepSeek 已在真实运行的 Host/Slave 环境中检查设备、读取 `set_position` schema，
提出 `3.25 mL @ 5.0 mL/s`，在审批前保持 `awaiting_approval`；批准后虚拟泵回执与设备状态均为
3.25 mL。独立进程 E2E 还验证 UI 的 UUID handle 能把第一动作 `final_position=7.5` 注入第二动作，
并在 Host 历史中留下两个成功 Job。它证明闭环可运行和可审计，不被夸大为已发现普适窗口。

**下一步。** 运行四组同预算 campaign；注入断连、超时、重复审批、越界和驱动版本变化；再在
至少一种真实泵上用更窄安全范围复测。公开虚拟环境、协议、测试、脱敏日志和分析脚本；闭源模型
仅负责提议/工具选择，可替换为其他兼容 Provider 或本地策略。

**Demo：** <https://fdbf2c5628bd5c.lhr.life>

**稳定前端：** <https://xuwznln.github.io/OpenLab-site/>

**代码：** Uni-Lab-OS `feat/goai-agent-lab-explorer`；OpenLab `feat/goai-agent-lab-explorer-ui`
