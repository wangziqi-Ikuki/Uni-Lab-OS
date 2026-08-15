# GOAI 开放探索赛题提交包

项目名称：**UniLabOS Agent Lab：面向异构自动化实验设备的可审计操作窗口探索环境**

本目录把官方要求、初赛正文、Demo、复现说明和已验证的闭环证据放在同一处。初赛上传时
优先使用 `dist/GOAI-开放探索-初赛问题定义-UniLabOS-Agent-Lab.pdf`；它被固定排成四页。

## 可直接使用的文件

| 文件 | 用途 |
|---|---|
| `dist/GOAI-开放探索-初赛问题定义-UniLabOS-Agent-Lab.pdf` | 初赛必交，严格四页 |
| `dist/GOAI-开放探索-初赛问题定义-UniLabOS-Agent-Lab.docx` | 可编辑备份，提交前可补团队信息 |
| `dist/GOAI-UniLabOS-Agent-Lab-项目一页纸.pdf` | 决赛一页纸预备件，严格一页 |
| `01-preliminary-problem-definition.md` | 四页正文源文件 |
| `02-official-requirements-checklist.md` | 全赛程提交物与合规核对 |
| `03-demo-script.md` | 4 分钟现场 Demo 脚本与故障降级 |
| `04-reproducibility.md` | 分支、依赖、启动、测试与复现 |
| `05-one-page-summary.md` | 项目一页纸源文件 |
| `06-video-transcript-notes.md` | 官方视频/分享材料要点转录整理 |
| `07-origin-model-data-disclosure.md` | 已有项目、闭源模型、数据与许可证披露 |
| `evidence/live-agent-loop.json` | 脱敏后的真实 Agent→审批→Slave 回执证据 |
| `evidence/process-e2e.json` | UI payload、handle、ROS Action 进程级回归证据 |

## Demo 入口

- **完整在线交互 Demo（当前）**：<https://fdbf2c5628bd5c.lhr.life>
- **稳定前端展示地址**：<https://xuwznln.github.io/OpenLab-site/>
- **后端实现分支**：<https://github.com/deepmodeling/Uni-Lab-OS/tree/feat/goai-agent-lab-explorer>
- **微前端实现分支**：<https://github.com/Xuwznln/OpenLab/tree/feat/goai-agent-lab-explorer-ui>

完整 Demo 地址由当前 Host 机器上的临时 HTTPS 隧道提供，只有隧道进程和 Host/Slave 服务
在线时可用；稳定 Pages 地址用于长期展示界面，但本身不托管实验后端。正式提交前如需长期
无人值守访问，应把同一套 Vite + Host `:8002` 部署到固定域名，而不是改变前端协议。

## 当前可证明与不可证明的边界

已证明：网页侧栏能让模型检查真实 Host/Slave、读取动作 schema 和 handle、提出受审批动作，
批准后经 Host Scheduler → HostNode → ROS Action → Slave 虚拟泵执行，并把结果、遥测与审计
记录收回；进程级测试还证明前一个动作的 `final_position` 能通过 UUID handle 注入后一个动作。

尚未声称：一次虚拟泵成功不能证明已经找到普适操作窗口，也不能替代真实仪器标定。初赛文档
将其定位为“最小环境和闭环可行性证据”，复赛研究结论必须来自多轮基线、故障注入和至少一种
真实设备验证。

## 生成文件

```bash
/home/wz/miniforge3/envs/unilab2/bin/python \
  docs/competition/goai-open-track/tools/render_submission.py
```

脚本需要 `reportlab` 和 `python-docx`，生成物写入 `dist/`。生成后用
`pdfinfo` 检查初赛 PDF 为 4 页、一页纸为 1 页。
