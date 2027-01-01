# Heimdl

**一块轻量的决策板，帮你盯住多个 AI 编码会话。**

[English](README.md)

打开它，十秒内知道：

- 什么**等你定**
- 什么在推进
- 什么刚变了

在页面上答复，agent 会取走。支持 MCP 的 agent 都能用。目前能自动读取 Claude Code 的会话状态，其他宿主可以加适配。

> **状态：尚未发布。** 代码正在迁入这个仓库，现在还不能安装。进度见[迁移说明](docs/implementations/2027-01-01-initial-migration/README.md)（英文）。

## 谁做什么

一个 proxy，多个 controller，一块板。

```mermaid
flowchart LR
    U([你]) <--> P[Proxy]
    subgraph H["Heimdl 显示这一层"]
        direction TB
        C1[Controller A]
        C2[Controller B]
    end
    P --> C1 & C2
    C1 --> W1[Workers]
    C2 --> W2[Workers]
```

| 级 | 做什么 | 是什么 |
|---|---|---|
| 1. **Proxy** | 替你办事：和你对话、派活、验收 | bot 或会话 |
| 2. **Controller** | 把一摊事从头做到完 | 会话 |
| 3. **Worker** | 做单个步骤 | 通常是子代理 |

## 有什么不同

- **要你定的事写在它所属的任务上。** 没有单独的待办栏，不用再回想这说的是哪件事。
- **判断和事实分开。** agent 写它的判断；会话在不在跑、PR 合没合，由程序去读。两边矛盾时，板子会标出来。
- **答复有回音。** 依次显示已保存、已看到、已处理；没人取走，页面会告诉你。
- **不绑定任何宿主。** agent 通过 MCP 或命令行接入，各宿主的支持放在小小的适配层里。

它在你自己的电脑上运行，只用 Python 标准库和 SQLite，没有构建步骤。

## 文档

从[文档地图](docs/README.md)开始（英文）。界面目前是中文，英文以后再加。

## 名字的由来

取自北欧神话里的守望者 Heimdall（海姆达尔），他能看见每一个世界。在这里，每个 controller 看着一个世界。

## 许可证

[MIT](LICENSE)
