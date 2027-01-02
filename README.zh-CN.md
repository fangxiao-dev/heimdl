# Heimdl

**一块轻量的决策板，帮你盯住多个 AI 编码会话。**

[English](README.md)

打开它，十秒内知道：

- 什么**等你定**
- 什么在推进
- 什么刚变了

在页面上答复，agent 会取走。支持 MCP 的 agent 都能用。目前能自动读取 Claude Code 的会话状态，其他宿主可以加适配。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/board-dark.zh-CN.png">
  <img alt="Heimdl 里名为 Checkout v2 的空间（示例数据为英文）。一件任务在问是否保留游客结账，给了两个选项并标出建议；下面进行中的任务带 PR 状态，等待中的任务收成一行，会话已结束的任务带一个小提示标志。" src="docs/images/board-light.zh-CN.png">
</picture>

> **状态：预发布。** 克隆下来就能用，还没有发过版本。

## 谁做什么

一个 proxy，多个 controller，一块板。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/roles-dark.svg">
  <img alt="你指挥唯一的 proxy，proxy 指挥 Controller A 和 Controller B，每个 controller 再派活给自己的 Workers。决策板 Heimdl 显示 controller 这一层：A 在跑，B 等你拍板。proxy 把进展写给 Heimdl、取走答复，你在上面查看和拍板。" src="docs/images/roles-light.svg">
</picture>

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

## 试一下

只需要 Python 3.10 或更新版本，不用装任何包，也没有构建步骤。

```sh
git clone https://github.com/fangxiao-dev/heimdl
cd heimdl
python src/heimdl/server.py --port 4800 --db data/example.db --lang zh
```

另开一个终端，在同一目录里填入虚构的示例数据：

```sh
python examples/demo_board.py --url http://127.0.0.1:4800
```

打开 <http://127.0.0.1:4800>。会话状态 5 分钟、PR 状态 30 分钟后过期，再运行一次脚本即可刷新。

## 正式使用

起一块空板，库在 `data/board.db`：

```sh
python src/heimdl/server.py --lang zh
```

参数：`--port`（默认 4720）、`--db`、`--lang`（`zh` 或 `en`，默认 `en`）、`--user`（你的答复记在哪个名字下，见下）、`--allow-origin`。用启动器时，在它的配置里写 `"lang"`。

服务只监听 `127.0.0.1`。要从手机访问，在前面放一条私有通道，并放行它的来源：`--allow-origin https://board.example.net`。

**你的名字。** 页面上的答复和留言记在一个名字下，只有这个名字写的才当作你的话交给 agent。新板用 `user`。用 `--user` 或启动配置里的 `"user"` 改。以前私用版本留下的库，只能从页面上点选过的答复里认出名字；没有这种答复就要显式配置，否则以前的留言到不了 agent。

## 接入 agent

agent 通过 MCP 或命令行写板，服务要先开着。

MCP，支持 stdio 服务器的宿主都行：

```json
{
  "mcpServers": {
    "heimdl": {
      "command": "python",
      "args": ["/path/to/heimdl/src/heimdl/mcp_server.py", "--by", "my-host"]
    }
  }
}
```

Claude Code：

```sh
claude mcp add --scope user heimdl -- python /path/to/heimdl/src/heimdl/mcp_server.py --by claude-code
```

命令行：

```sh
python src/heimdl/tb.py --by proxy update '{"space": "官网", "intro": "公司新官网。"}'
python src/heimdl/tb.py --by proxy task "官网" pages --title "写页面内容"
python src/heimdl/tb.py --by proxy ask "官网" "用哪个域名？" --task pages --option "example.org" --option "example.net"
python src/heimdl/tb.py brief
```

两者默认连 `http://127.0.0.1:4720`，换地址用 `--url` 或 `TB_URL`。六个 MCP 工具和全部命令见[接口说明](docs/specs/api.md)（英文）。

## 可选：读取会话和 PR

适配层上报会话和 PR 的实际状态，板子就能指出它和 agent 写的哪里对不上。把 `run.example.json` 复制成 `run.json`、改好，一条命令全部启动：

```sh
python src/heimdl/run.py --config run.json
```

- `github` 需要已登录的 [GitHub CLI](https://cli.github.com/)。它还会读任务在等的链接上的新评论，只读不写。不想看的账号（比如你的 agent 自己用的号、话多的机器人）写进 `"ignore_authors": ["账号名"]`。
- `claude_code` 读后台会话的状态。把登记名对到 job id，或把 `discover` 设为小时数，自动收进正在跑的会话。加上 `"desktop": true`，Claude 桌面版的会话也一起读。开了会话摘要的话，桌面会话的最近消息也会发给模型服务商。
- `hermes` 上报 proxy 在聊天里问过的问题，读的是宿主上一个钩子写出的小文件。

**模型扫描。** 在 `run.json` 里加 `"scan": {}`、配好密钥（`DEEPSEEK_API_KEY`），再到设置面板里打开，模型才会找可能能解开的任务，最多每两小时一次，把线索留给你的 agent。**默认关闭**，agent 没有打开它的命令。打开后，卡着的任务、新的变化记录、相关链接上的评论原文和 PR 标题会发给模型服务商，离开本机。不写这一项就没有这个功能。

**会话摘要。** `claude_code` 可以让便宜的模型给每个会话写一句摘要。**默认关闭**。打开后，会话名和最近的消息会发给模型服务商。

## 文档

从[文档地图](docs/README.md)开始（英文）。页面有中文和英文两种。只给 agent 看的话（比如工具说明）目前仍是中文。

## 名字的由来

取自北欧神话里的守望者 Heimdall（海姆达尔），他能看见每一个世界。在这里，每个 controller 看着一个世界。

## 许可证

[MIT](LICENSE)
