# 复现说明

## 固定版本

- 后端：`deepmodeling/Uni-Lab-OS`，分支 `feat/goai-agent-lab-explorer`，基线提交
  `5ea2ceca`（或该分支更新后的提交）。
- 前端：`Xuwznln/OpenLab`，分支 `feat/goai-agent-lab-explorer-ui`，基线提交
  `4147e4f`（或该分支更新后的提交）。
- Python：3.11；Node.js：22+；pnpm：10.30.3；ROS 2 + `unilabos_msgs`。
- 进程 E2E 在 Cyclone DDS 定向 loopback 上运行；产品仍支持原 ROS/Fast DDS 组网。

## 获取与安装

```bash
git clone https://github.com/deepmodeling/Uni-Lab-OS.git
cd Uni-Lab-OS
git switch feat/goai-agent-lab-explorer
pip install -e .

git clone https://github.com/Xuwznln/OpenLab.git
cd OpenLab
git switch feat/goai-agent-lab-explorer-ui
pnpm install --frozen-lockfile
```

## 模型配置

凭据只注入 Host 环境，绝不能写进 `.env`、源码或前端：

```bash
export UNILABOS_AGENT_BASE_URL=https://api.deepseek.com
export UNILABOS_AGENT_MODEL=deepseek-v4-flash
export UNILABOS_AGENT_THINKING=disabled
read -rs UNILABOS_AGENT_API_KEY
export UNILABOS_AGENT_API_KEY
```

不配置 Provider 时自动使用 `local_explorer`。它不是通用大模型，但沿用相同会话、工具、审批、
执行和持久化协议，适合离线复现控制链路。

## Host/Slave 启动结构

Host 默认拥有 Scheduler、Inventory、Site/Material、设备状态、Workflow 历史和 Agent 审计库；
Slave 只声明自己的唯一设备 ID，通过 HostLink 连接 Host，并由 ROS Action 执行设备动作。推荐用
独立临时目录存储测试数据库，避免污染正式实验记录。

```bash
# Host（示意；端口 8002/7302）
python -m unilabos --config host_config.py --working_dir /tmp/goai/host \
  --backend ros --skip_env_check --disable_browser --app_bridges fastapi \
  --graph unilabos/test/experiments/empty_devices.json \
  --host_node_name goai_host --hostlink_addr 127.0.0.1:7302 --port 8002 \
  --edge_inventory_db /tmp/goai/inventory.db \
  --edge_device_state_db /tmp/goai/device_state.db \
  --edge_workflow_history_db /tmp/goai/workflow_history.db

# Slave（另一个终端，端口 8003）
python -m unilabos --config slave_config.py --working_dir /tmp/goai/slave \
  --backend ros --skip_env_check --disable_browser --app_bridges fastapi \
  --graph unilabos/test/experiments/mock_devices/mock_pump.json \
  --is_slave --hostlink_addr 127.0.0.1:7302 --port 8003

# 前端（同源 /api 代理到 Host）
OPENLAB_EDGE_PROXY_TARGET=http://127.0.0.1:8002 \
  pnpm exec vite --host 0.0.0.0 --port 5180
```

若本机 ROS 发现不稳定，设置 `RMW_IMPLEMENTATION=rmw_cyclonedds_cpp`，并按进程 E2E 测试中的
`CYCLONEDDS_URI` 使用 `127.0.0.1` 定向 peer。各设备 ID 必须全局唯一；空 Slave 不应作为有效
设备节点参与实验。

## 自动验证

```bash
# 后端 Agent、审批和远端 Slave action 枚举
pytest -q tests/app/test_agent_lab.py tests/app/test_remote_device_actions.py

# UI wire payload → Host scheduler → ROS Action → Slave → handle → 历史
UNILAB_NETWORKING_TEST=1 pytest -q \
  tests/networking/test_workflow_host_slave_e2e.py

# 前端协议与应用
pnpm run protocol:check
pnpm run protocol:test
pnpm run app:build
pnpm run build
```

进程 E2E 应得到 `1 passed`，并验证两个 Job 成功、第二个动作收到第一个动作返回的
`final_position=7.5`。完整证据见 `evidence/process-e2e.json`。

## 复赛实验可重复性

每个 campaign 需额外保存：Git SHA、设备/驱动版本、图文件 hash、Site UUID、Material UUID、
模型/策略版本、随机种子、温度、硬边界、ε/T、最大实验次数、全部批准/拒绝、原始回执与遥测。
虚拟和真实设备数据分目录保存；分析脚本只读原始日志并产出派生指标，禁止覆盖原始记录。
