# Agent Skills

面向 Codex 的开源 Skill 合集。每个 Skill 独占一个目录，可单独安装。

| Skill | 当前正式版 | 用途 |
| --- | --- | --- |
| [Project Team](project-team/README.md) | [1.12.1](https://github.com/longye-888/agent-skills/releases/tag/1.12.1) | 按项目目标组织多智能体分工、交稿、独立审查和本地集成 |

## 快速开始

从 [正式版本](https://github.com/longye-888/agent-skills/releases) 下载源码并解压，把所需的完整 Skill 目录复制到目标项目的 `.agents/skills/` 下。在新的 Codex 会话中调用它，例如：

> 用 $project-team 帮我安排这个项目的分工，先给出只读预览。

Project Team 默认采用交稿模式。安装 Skill 不会自动安装 Git 或 Codex 钩子。启用前请阅读[使用说明](project-team/README.md)。

## 技术交流

如果你在使用中遇到问题，或想交流 Skill 开发经验，欢迎用微信扫码加我好友。

<img src=".github/assets/wechat.jpg" alt="微信好友二维码" width="280">

## 许可证

[MIT](LICENSE)
