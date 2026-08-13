# Uni-Lab 启动指南

安装完毕后，可以通过 `unilab` 命令行启动：

```bash
Start Uni-Lab Edge server.

options:
  -h, --help            show this help message and exit
  -g GRAPH, --graph GRAPH
                        Physical setup graph file path.
  -c CONTROLLERS, --controllers CONTROLLERS
                        Controllers config file path.
  --registry_path REGISTRY_PATH
                        Path to the registry directory
  --working_dir WORKING_DIR
                        Path to the working directory
  --backend {basic,hostlink,ros2,dora}
                        Runtime backend: basic (in-process), hostlink (distributed,
                        no ROS), ros2 (default), or dora.
  --app_bridges [APP_BRIDGES ...]
                        Application bridges. Defaults depend on the selected backend.
  --material_source {microbackend,backend,auto}
                        Host material query source (default: microbackend).
  --material_service_mode {embedded,external}
                        Start the DB in this host or use a separate microbackend process.
  --material_microbackend_addr MATERIAL_MICROBACKEND_ADDR
                        External microbackend API base (default external address: :8092/api/v1).
  --edge_scheduler      Enable the host Edge workflow scheduler (default).
  --no_edge_scheduler   Disable scheduler, device-state and workflow-history services.
  --edge_inventory_db EDGE_INVENTORY_DB, --material_db EDGE_INVENTORY_DB
                        Host-only SQLite path (default: ~/.unilabos/inventory.db).
  --edge_device_state_db EDGE_DEVICE_STATE_DB, --device_state_db EDGE_DEVICE_STATE_DB
                        Device-state SQLite path (default: ~/.unilabos/device_state.db).
  --edge_workflow_history_db EDGE_WORKFLOW_HISTORY_DB, --workflow_history_db EDGE_WORKFLOW_HISTORY_DB
                        Workflow-history SQLite path (default: ~/.unilabos/workflow_history.db).
  --is_slave, --is-slave
                        Run the backend as slave node (without host privileges).
  --hostlink_addr HOSTLINK_ADDR
                        Slave 连接的 Host 微后端或 Host 监听地址（默认端口 7302）。
  --host_node_ip HOST_NODE_IP, --host-node-ip HOST_NODE_IP
                        Slave 指定 Host IP/主机名（与 --hostlink-port 组合，等价于
                        --hostlink_addr ip:port）。
  --hostlink_port HOSTLINK_PORT, --hostlink-port HOSTLINK_PORT
                        HostLink TCP 端口，默认 7302，与管理端口独立。
  --hostlink_bind HOSTLINK_BIND, --hostlink-bind HOSTLINK_BIND
                        Host 监听地址（默认 0.0.0.0）。
  --hostlink_advertise_ip ADDR, --hostlink-advertise-ip ADDR
                        多网卡时 Host 对外发布的 IP。
  --disable_hostlink, --disable-hostlink
                        完全关闭 HostLink，使用原 ROS2 发现流程。
  --ros_domain_id ROS_DOMAIN_ID, --ros-domain-id ROS_DOMAIN_ID
                        Host 通过 HostLink 握手下发给 Slave 的 ROS domain id。
  --ros_discovery_range {...}, --ros_static_peers ..., --no_ros_assist
                        ROS2 发现策略（详见「分布式组网」一节）。
  --ros_discovery_port ROS_DISCOVERY_PORT
                        Host 托管的 Fast DDS UDP 端口；0 表示复用 HostLink 数字端口。
  --ros_discovery_server ROS_DISCOVERY_SERVER
                        外部 Fast DDS ip:port；传 off 可禁用 Host 托管服务。
  --slave_no_host, --slave-no-host
                        显式允许 Slave 离线启动；HostLink 仍在后台重连。
  --upload_registry     已停用；模板写入请使用独立 template-sync 初始化 Job
  --config CONFIG       Configuration file path, supports .py format Python config files
  --port_management PORT_MANAGEMENT, --port-management PORT_MANAGEMENT, --port PORT_MANAGEMENT
                        管理端 HTTP/Web API 与主微前端端口，默认 8002
  --disable_browser, --disable-browser
                        只禁止自动打开浏览器，管理端服务仍会启动
  --2d_vis              Enable 2D visualization when starting pylabrobot instance
  --visual {rviz,web,disable}
                        Choose visualization tool: rviz, web, or disable
  --ak AK               Access key for laboratory requests
  --sk SK               Secret key for laboratory requests
  --addr ADDR           Laboratory backend address
  --skip_env_check      Skip environment dependency check on startup
  --complete_registry   Complete registry information
```

## 启动流程详解

Uni-Lab 的启动过程分为以下几个阶段：

### 1. 参数解析阶段

- 解析命令行参数
- 处理参数格式转换（支持 dash 和 underscore 格式）

### 2. 环境检查阶段 (可选)

- 默认进行环境依赖检查并自动安装必需包
- 使用 `--skip_env_check` 可跳过此步骤

### 3. 配置文件处理阶段

您可以直接跟随 unilabos 的提示进行，无需查阅本节

- **工作目录设置**：
  - 如果当前目录以 `unilabos_data` 结尾，则使用当前目录
  - 否则使用 `当前目录/unilabos_data` 作为工作目录
  - 可通过 `--working_dir` 指定自定义工作目录

- **配置文件查找顺序**：
  1. 使用 `--config` 参数指定的配置文件
  2. 在工作目录中查找 `local_config.py`
  3. 首次使用时会引导创建配置文件

### 4. 服务器地址配置

支持多种后端环境：

- `--addr test`：测试环境 (`https://leap-lab.test.bohrium.com/api/v1`)
- `--addr uat`：UAT 环境 (`https://leap-lab.uat.bohrium.com/api/v1`)
- `--addr local`：本地环境 (`http://127.0.0.1:48197/api/v1`)
- 自定义地址：直接指定完整 URL

### 5. 认证配置

- **必需参数**：`--ak` 和 `--sk` 必须同时提供
- 命令行参数优先于配置文件中的设置
- 未提供认证信息会导致启动失败并提示注册实验室

### 5.1 Host Edge 微后端

Host 默认启用完整 Edge 微后端，无需额外参数：

- Edge Scheduler：DAG 拆解、锁和重排；
- `inventory.db`：物料、关系、预留和账本；
- `device_state.db`：设备属性当前值和变化历史；
- `workflow_history.db`：工作流和 Job 执行审计。
- HostLink：监听全部 Slave、维护连接与心跳、代理物料请求；
- ROS 网络策略：由微后端在握手中统一下发 domain、发现范围、静态对端和
  Discovery Server。

微前端默认连接 Host `:8002` 即可使用调度、实体、设备状态和
工作流历史接口：

```bash
unilab -g graph.json
```

三个数据库路径均可覆盖：

```bash
unilab -g graph.json \
  --material_db ~/.unilabos/inventory.db \
  --device_state_db ~/.unilabos/device_state.db \
  --workflow_history_db ~/.unilabos/workflow_history.db
```

仅在明确需要降级运行时使用 `--no_edge_scheduler`；这会同时关闭微前端的
调度、设备状态和工作流历史能力，物料查询服务仍可保留。

查询来源和部署方式均可通过 UniLabOS 启动参数切换：

```bash
# 强制查询正式后端
unilab -g graph.json --material_source backend

# 微后端优先，未命中后查询正式后端
unilab -g graph.json --material_source auto

# 物料微后端作为独立进程运行；Host 只通过 HTTP IPC 访问
ULAB_INVENTORY_DB=~/.unilabos/inventory.db \
python -m unilabos.app.scheduler.main
unilab -g graph.json --material_service_mode external \
  --material_microbackend_addr http://127.0.0.1:8092/api/v1
```

Slave 不启动物料服务，也不会打开 `--material_db` 指定的 SQLite；它只能经
HostLink 请求 Host 微后端持有的物料服务：

```bash
unilab --is_slave --hostlink_addr 192.168.1.10:7302 -g slave-graph.json
```

Host 微后端先于 ROS HostNode 启动并监听 `0.0.0.0:7302`。HostNode 创建后只挂接
运行时资源树，不再创建 TCP 服务或决定 ROS 网络策略。普通 Slave 会持续等待 Host，
在 `rclpy.init` 前完成握手并应用 Host 下发配置，因而不会出现“先按本地 ROS 启动、
后连上 Host 却无法应用配置”的半连接状态。仅显式传入 `--slave_no_host` 时允许离线
启动；该模式使用本地 ROS 配置，同时 HostLink 在后台持续重连。

默认 `--material_source microbackend` 时，HostNode 的启动资源只进入本地运行时树，
不会因为启用了 FastAPI 就上传到 `remote_addr`。`auto` 也只表示查询未命中时可回源，
不授予旧正式后端写权限；只有显式选择 `--material_source backend` 才挂接旧资源树写入桥。
未提供 `-g` 时，本地 Host 以合法空图启动并等待 Slave；不会为了取得启动图访问正式后端。
Slave 仍必须报送至少一个启动设备，空图会按组网约束拒绝启动。

默认端口模式是定向且便于部署的：HostLink 在 TCP `7302` 监听控制面，同时 Fast DDS
Discovery Server 在 UDP `7302` 监听 ROS 发现；Slave 只需一个
`--hostlink_addr 192.168.1.10:7302` 即可得到 IP、端口和 domain。TCP 与 UDP 可使用
同一数字端口。如网络策略要求分开，可在 Host 增加 `--ros_discovery_port 11811`；已有
独立发现服务时用 `--ros_discovery_server ip:port`；排障时用
`--ros_discovery_server off` 保留原 ROS 发现方式。

Slave 会在握手中报送本次启动图里所有 `type=device` 的设备 ID。设备 ID 全网唯一，因此
Host 以 `device_ids` 作为逻辑 Slave 身份：同一设备集合重连不会产生重复 peer，同一
台机器启动不同设备集合则会显示为不同 Slave。运行时 Slave 的启动图至少要包含一个
设备；空图会直接启动失败，测试应使用 `virtual_*` / `*.mock` 设备。Host 空图仍然合法，
因为它可以只承担微后端、调度和多 Slave 管理。协议层的旧客户端才回退到机器名。

### 6. 设备图谱加载

支持两种方式：

- **本地文件**：使用 `-g` 指定图谱文件（支持 JSON 和 GraphML 格式）
- **远程资源**：不指定本地文件即可

### 7. 注册表构建

- 构建设备和资源注册表
- 支持自定义注册表路径 (`--registry_path`)
- 可选择补全注册表信息 (`--complete_registry`)

### 8. 设备验证和注册

- 验证设备连接和端点配置
- 自动注册设备到云端服务

### 9. 通信桥接配置

- **WebSocket**：实时通信和任务下发
- **FastAPI**：HTTP API 服务和物料更新

### 10. 可视化和服务启动

- 可选启动可视化工具 (`--visual`)
- 启动 Web 信息服务 (默认端口 8002)
- 启动后端通信服务

## 使用配置文件

Uni-Lab 支持使用 Python 格式的配置文件进行系统设置。通过 `--config` 参数指定配置文件路径：

```bash
# 使用配置文件启动
unilab --config path/to/your/config.py
```

配置文件包含实验室和 WebSocket 连接等设置。有关配置文件的详细信息，请参阅[配置指南](../advanced_usage/configuration.md)。

## 初始化信息来源

启动 Uni-Lab 时，可以选用两种方式之一配置实验室设备：

### 1. 组态&拓扑图

使用 `-g` 时，组态&拓扑图应包含实验室所有信息，详见{ref}`graph`。目前支持 GraphML 和 node-link JSON 两种格式。格式可参照 `tests/experiments` 下的启动文件。

### 2. 分别指定控制逻辑

使用 `-c` 传入控制逻辑配置。

不管使用哪一种初始化方式，设备/物料字典均需包含 `class` 属性，用于查找注册表信息。默认查找范围都是 Uni-Lab 内部注册表 `unilabos/registry/{devices,device_comms,resources}`。要添加额外的注册表路径，可以使用 `--registry_path` 加入 `<your-registry-path>/{devices,device_comms,resources}`，只输入<your-registry-path>即可，支持多次--registry_path指定多个目录。

## 通信中间件 `--backend`

Uni-Lab 对外提供四个 backend 名称。名称、能力和实现入口由
`unilabos.app.backend.BACKEND_PROFILES` 统一管理：

| Backend | 定位 | 默认 App bridges | Host/Slave | 可视化 |
|---|---|---|---|---|
| **basic** | 单进程直接加载纯 Python 设备驱动，不使用通信中间件；跳过工作站聚合节点 | 无 | 不支持 | 不支持 |
| **hostlink** | Basic 驱动通过 HostLink TCP 组网，不启动 rclpy/DDS；可加载 ROS message 包并以 JSON 传输；支持设备发现、双向动作调用、Topic、状态和物料树同步 | 无 | 支持 | 不支持 |
| **ros2**（默认） | 完整 ROS 2 分布式运行时 | `websocket fastapi` | 支持 | 支持 |
| **dora** | 独立 dora-rs dataflow 运行时 | 无 | 暂不支持 | 暂不支持 |

典型启动命令：

```bash
# 轻量本地驱动运行；不启动 WebSocket/FastAPI
unilab -g graph.json --backend basic

# Python Link Host：监听 7302，并运行 host.json 中的本地驱动
unilab -g host.json --backend hostlink --hostlink-port 7302

# Python Link Slave：连接 Host，并发布 slave.json 中的设备/状态
unilab -g slave.json --backend hostlink --is-slave \
  --host-node-ip 192.168.1.10 --hostlink-port 7302

# 完整 ROS 2 运行时；不写 --backend 时也使用 ros2
unilab -g graph.json --backend ros2

# Dora 独立运行时；不会同时启动 ROS 2 backend
unilab -g graph.json --backend dora
```

兼容期内，旧名称 `ros` 会映射到 `ros2`，`simple` 会映射到 `basic`，并输出弃用提示。
原 `automancer` 只有不可运行的占位分支，现已从可选项移除。

### Dora 依赖

Dora 的 Python 包名是 `dora-rs`，导入名是 `dora`；命令行工具名是 `dora-cli`。
Python 依赖与 Uni-Lab 默认环境隔离安装：

```bash
pip install -e ".[dora]"
cargo install dora-cli

dora --version
python -c "from dora import Node; import pyarrow"
```

也可以使用 [Dora 官方安装脚本](https://dora-rs.ai/dora/getting-started/quickstart)。
Uni-Lab 会在 backend 线程启动前检查 CLI、Python API 和 PyArrow，缺失时直接给出错误。

## 端云桥接 `--app_bridges`

ROS2 backend 提供以下端云通信方式：

- **websocket**：旧协议和 Edge 独立运行测试使用
- **edge_control**：生产协议；WebSocket 只传 UUID、命令类别和 ACK，HTTP 传运行参数、反馈和结果
- **FastAPI**：负责端对云物料更新和 HTTP API

生产模式使用后端调度器，不启动 Edge 内置调度微后端，示例：

```bash
unilab --graph graph.json --backend ros2 \
  --app_bridges edge_control fastapi \
  --addr http://backend:8080/api/v1 \
  --schedule_addr http://scheduler:8081 \
  --edge_api_key "$EDGE_API_KEY" \
  --edge_key lab-edge-01
```

启用 `edge_control` 时，默认将物料事实来源切换到正式后端，并自动关闭本地
`EdgeScheduler`。只有显式指定 `--material_source microbackend` 时才保留本地物料服务。
设备根节点必须配置非空且与后端 Material 一致的 `barcode`，注册才能成功。

`basic`、`hostlink` 和 `dora` 当前没有兼容的 HostNode bridge，因此默认不加载这些桥，也会拒绝
显式传入不支持的组合。若要让 ROS2 也不启动桥，可以使用空参数：

```bash
unilab -g graph.json --backend ros2 --app_bridges
```


## 分布式组网

Host/Slave 可选择 `ros2` 或不启动 DDS 的 `hostlink` backend。启动时加入
`--is_slave` 将作为从站，不加将作为主站：

- **主站 (host)**：Edge 微后端持有数据库、监听所有 Slave、下发 ROS 配置，同时负责对云端通信
- **从站 (slave)**：不持有数据库文件；物料查询只能经 HostLink 访问 Host 微后端。
  默认必须等待 Host；仅故障排查或隔离测试时用 `--slave_no_host` 离线降级

`ros2` backend 下，为 Slave 配置 Host 的 `--hostlink_addr` 后，局域网内的 Host 与多个
Slave 会建立统一组网。HostLink 负责身份、心跳、物料查询和定向发现参数；设备指令与结果
仍由 HostNode 通过 ROS Action 收发。只有 ROS Action endpoint 已匹配的设备才会显示为在线。

`ros2` 使用 DDS 上的 ROS Action/Topic；`hostlink` 直接在 TCP 长连接上同步注册表声明的设备描述、
状态，执行动作并转发 JSON Topic。设备代码可以继续使用通用节点的
`create_publisher(...).publish(...)` 和 `create_subscription(...)` 写法。

HostLink 可以加载 `std_msgs`、`geometry_msgs`、`unilabos_msgs` 等 ROS message Python 包，
使用其中的消息类和字段定义做类型解析。Topic、Action 参数、结果、feedback 和状态在发送时都会
递归转换为 UTF-8 JSON，因此消息类型本身不要求使用 DDS。驱动直接依赖 ROS graph、TF、RViz
插件或某个 rclpy Node/Service 时，仍需使用 `ros2`，或者先把该调用接入通用节点接口。

驱动需要在后台安排异步函数时，使用 `node.run_async_func(async_function, **kwargs)`；它会根据
当前 backend 选择 ROS executor 或 Python asyncio loop。不要在驱动中直接引用
`ROS2DeviceNode.run_async_func`。

推荐由 Host 统一发布 ROS2 domain，Slave 只指定 Host IP：

```bash
# Host：8002 是管理 Web/API 和主微前端端口，7302 是 HostLink TCP
unilab -g host.json --port-management 8002 \
  --hostlink-port 7302 --ros-domain-id 42

# Slave：管理端口只影响本机 Web/API；HostLink 目标端口单独配置
unilab -g slave.json --is-slave \
  --host-node-ip 192.168.1.10 --hostlink-port 7302 --port-management 8003
```

主要组网参数：

- `--host-node-ip`：Slave 指定 Host IP/主机名。
- `--port-management` / `--port_management`：管理端 HTTP/Web API 和主微前端端口，默认 `8002`；`--port` 是兼容缩写。
- `--disable-browser` / `--disable_browser`：只禁止启动时自动打开浏览器，不会停止管理端口。
- `--hostlink-port`：HostLink TCP 端口，默认 `7302`，与管理端口独立。
- `--hostlink-bind` / `--hostlink-advertise-ip`：Host 监听地址与多网卡发布地址。
- `--ros-domain-id`：Host 下发给 Slave 的 ROS2 domain。
- `--ros-discovery-range` / `--ros-static-peers` / `--ros-discovery-server`：ROS2 发现策略。
- `--no-ros-assist`：仅用于 ROS2 backend；保留 HostLink 设备发现，不覆盖 Slave 的 ROS2 环境。
- `--disable-hostlink`：完全关闭 HostLink，使用原 ROS2 发现流程。

选择 `--backend hostlink` 时不能使用 `--disable-hostlink`，Slave 也必须提供
`--host-node-ip`。当前该 backend 不启动 `8002` 管理端或微前端；`7302` 只供
Host/Slave 进程通信。需要 Web/API 时仍使用 `ros2` backend。

浏览器和主微前端访问管理端口（默认 `8002`），不会访问 HostLink 的 `7302`。
即使使用 `--disable-browser`，前端仍可手动访问 `http://<节点 IP>:8002`。

## 可视化选项

### 2D 可视化

使用 `--2d_vis` 在 PyLabRobot 实例启动时同时启动 2D 可视化。

### 3D 可视化

通过 `--visual` 参数选择：

- **rviz**：使用 RViz 进行 3D 可视化
- **web**：使用 Web 界面进行可视化 (基于Pylabrobot)
- **disable** (默认)：禁用可视化

## 实验室管理

### 首次使用

如果是首次使用，系统会：

1. 提示前往 https://leap-lab.bohrium.com 注册实验室
2. 引导创建配置文件
3. 设置工作目录

### 认证设置

- `--ak`：实验室访问密钥
- `--sk`：实验室私钥
- 两者必须同时提供才能正常启动

## 完整启动示例

以下是一些常用的启动命令示例：

```bash
# 独立初始化步骤 1：以开发者身份事务性同步设备和器材模板
UNILAB_TEMPLATE_SYNC_DEVELOPER_TOKEN=developer-token \
  unilab --addr https://backend.example/api/v1 template-sync

# 独立初始化步骤 2：通过正式后端接口创建组态图中的设备和器材实例
UNILAB_INSTANCE_SYNC_TOKEN=instance-token \
  unilab --addr https://backend.example/api/v1 \
  --graph path/to/graph.json instance-sync

# 生产 Edge 启动前只读检查实例；常驻进程不持有上述写入 Token
unilab --addr https://backend.example/api/v1 \
  --graph path/to/graph.json instance-sync --check_only

# 使用远程资源启动
unilab --ak your_ak --sk your_sk

# 更新注册表
unilab --ak your_ak --sk your_sk --complete_registry

# 启动从站模式
unilab --ak your_ak --sk your_sk --is_slave

# 启用可视化
unilab --ak your_ak --sk your_sk --visual web --2d_vis

# 指定管理端口并禁止自动打开浏览器；HTTP/Web 服务仍在 8080 启动
unilab --ak your_ak --sk your_sk --port-management 8080 --disable-browser
```

## 常见问题

### 1. 认证失败

如果提示 "后续运行必须拥有一个实验室"，请确保：

- 已在 https://leap-lab.bohrium.com 注册实验室
- 正确设置了 `--ak` 和 `--sk` 参数
- 配置文件中包含正确的认证信息

### 2. 配置文件问题

如果配置文件加载失败：

- 确保配置文件是 `.py` 格式
- 检查配置文件语法是否正确
- 首次使用可让系统自动创建示例配置文件

### 3. 网络连接问题

如果无法连接到服务器：

- 检查网络连接
- 确认服务器地址是否正确
- 尝试使用不同的环境地址（test、uat、local）

### 4. 设备图谱问题

如果设备加载失败：

- 检查图谱文件格式是否正确
- 验证设备连接和端点配置
- 确保注册表路径正确
