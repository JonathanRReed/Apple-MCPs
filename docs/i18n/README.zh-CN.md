[English](../../README.md) | 简体中文 | [हिन्दी](README.hi.md) | [Español](README.es.md) | [العربية](README.ar.md)

> 本页为机器翻译，尚未由精通中文的人审校。如有出入，以[英文 README](../../README.md) 为准。`setup`、错误信息和其他文档目前只有英文。

# Apple-MCPs

这些 MCP 服务器让 AI 应用可以使用你 Mac 上的 Apple App。一个统一的服务器（[Apple-Tools-MCP](../../Apple-Tools-MCP/README.md)）涵盖十个 App。仅支持 macOS，采用 [MIT 许可证](../../LICENSE)。

## 你可以这样说

- “在周四找一个小时的空闲时间，给 Maya 起草一封回复，提议这个时间。”
- “今天早上有什么需要我处理的？”
- “五点提醒我给牙医打电话。”

## 安装

你需要 [uv](https://docs.astral.sh/uv/getting-started/installation/)、Xcode Command Line Tools（`xcode-select --install`）和 Python 3.11 或更高版本。运行一条命令，即可连接 Claude Code、Codex、Claude Desktop 或 Cursor，也可以输出 JSON 供其他应用使用：

```bash
uvx apple-tools-mcp setup
```

`setup` 会询问要授予多少访问权限，在保存之前显示改动，并引导你完成 macOS 的权限设置。它提供三个访问级别：

- `read`：助手只能读取，不会更改你 App 中的任何内容。
- `drafts`：助手可以起草邮件和编辑 App 中的内容，但不能发送邮件和信息，也不能运行快捷指令（仍然可以删除邮件、日程和备忘录）。
- `full`：助手可以发送、更改、删除，并运行任意快捷指令。

如果你希望由 AI 应用来引导，可以安装可选插件，然后让 AI 应用设置 Apple Tools。插件只包含一个用于设置和权限的 skill，连接服务器仍要通过 `setup` 完成。

- Claude Code：`/plugin install apple-tools --marketplace JonathanRReed/Apple-MCPs`
- Codex：先运行 `codex plugin marketplace add JonathanRReed/Apple-MCPs`，再运行 `codex plugin add apple-tools@apple-mcps`

<details>
<summary>手动连接</summary>

```bash
claude mcp add --transport stdio --scope user apple-tools -- uvx apple-tools-mcp
codex mcp add apple-tools -- uvx apple-tools-mcp
```

```json
{
  "mcpServers": {
    "apple-tools": {
      "command": "uvx",
      "args": ["apple-tools-mcp"]
    }
  }
}
```

</details>

如果想在 Claude Desktop 中使用，又不想打开终端，请从 [Releases](https://github.com/JonathanRReed/Apple-MCPs/releases) 下载 `.mcpb` 包，双击安装，然后在 Settings > Extensions > Apple Tools > Configure 中调整设置。`.mcpb` 包和 `setup` 只用其中一个，同时使用会让每个工具出现两次。

以后要更新时，重新启动 AI 应用即可。新版本发布后，`uvx` 在大约十分钟内就能自动获取。如果想固定在某个版本，请把配置中的 `apple-tools-mcp` 改为 `apple-tools-mcp@1.4.0`。

## 首次运行与权限

工具第一次访问某个 App 时，macOS 会请求授权，只有你本人可以批准。“邮件”、“备忘录”和“信息”的权限属于运行服务器的应用，所以换用另一个 AI 应用时，macOS 会再次请求。“日历”、“提醒事项”和“通讯录”的授权请求可能会以辅助程序的名义出现，例如 Apple Calendar MCP Helper。读取“信息”的历史记录需要“完全磁盘访问权限”（Full Disk Access），macOS 从不主动请求这项权限；如果不需要历史记录，可以跳过。随时可以运行 `uvx apple-tools-mcp doctor` 检查你的 Mac 和设置，它不会更改任何内容。

## 哪些操作无需经你确认

如果你手动连接并保留默认设置，助手可以通过“信息”发送信息、删除“备忘录”中的备忘录，并运行任意快捷指令，也可以更改“日历”、“邮件”、“提醒事项”、“通讯录”、“文件”和“系统”中的内容。默认情况下，助手可以在“邮件”中保存草稿，但不能发送邮件，不过仍然可以删除邮件。Claude Desktop 的 `.mcpb` 包默认还允许助手发送邮件。

你可以为“邮件”和“信息”开启确认提示。它们默认关闭，并且需要能显示 MCP 表单的 AI 应用。服务器的安全模式只限制更改，从不限制读取。服务器读取的所有内容都会交给你的 AI 应用，而该应用可能会把这些内容发送给其模型提供商。完整表格见 [SECURITY.md](../../SECURITY.md)。

## 支持的 App

| App | 功能 | macOS 权限 |
| --- | --- | --- |
| [邮件（Mail）](../../AppleMail-MCP/README.md) | 搜索、阅读、起草、发送、移动、删除、保存附件 | 自动化 |
| [日历（Calendar）](../../Apple-Calendar-MCP/README.md) | 读取、创建、更新、删除日程，查找空闲时间 | 日历 |
| [提醒事项（Reminders）](../../AppleReminders-MCP/README.md) | 读取、创建、更新、完成、删除提醒事项和列表 | 提醒事项 |
| [信息（Messages）](../../AppleMessages-MCP/README.md) | 读取历史记录，发送信息和文件，标记为已读 | 自动化；读取历史记录和发送文件需要完全磁盘访问权限 |
| [通讯录（Contacts）](../../AppleContacts-MCP/README.md) | 搜索、查找重复项、创建、更新、删除联系人 | 通讯录 |
| [备忘录（Notes）](../../AppleNotes-MCP/README.md) | 搜索、阅读、创建、更新、移动、删除备忘录和文件夹 | 自动化 |
| [快捷指令（Shortcuts）](../../AppleShortcuts-MCP/README.md) | 列出、查看、运行快捷指令 | 通常不需要 |
| [文件（Files）](../../AppleFiles-MCP/README.md) | 列出、搜索、读取、移动、添加标签、编辑、打开文件 | 默认为桌面、文稿、下载和 iCloud 云盘 |
| [系统（System）](../../AppleSystem-MCP/README.md) | Mac 信息、剪贴板、设置、通知、操作已获允许的 App 的图形界面 | 部分操作需要辅助功能（Accessibility）或自动化（Automation） |
| [地图（Maps）](../../AppleMaps-MCP/README.md) | 搜索地点、获取路线、打开 Apple 地图 | 无 |

有五个服务器会在首次使用时编译小型 Swift 辅助程序（日历、提醒事项、通讯录、地图和系统）。可选工具在配置之前保持关闭，涵盖[“家庭”快照、“照片”和“音乐”](../../Apple-Tools-MCP/README.md#photos-music-and-home)以及 [Apple“健康”App 导出的数据](../../Apple-Tools-MCP/README.md#apple-health-and-fitness)。

## 只用一个 App，或缩短工具列表

每个 App 也有单独的软件包，例如 `uvx apple-mcp-mail`，确切的包名见各自的 README。如果你的 AI 应用会把所有工具载入上下文，可以设置 `APPLE_AGENT_MCP_TOOL_LIST=search`，也可以把它的值设为 App 名称，例如 `calendar,mail`。未列出的工具仍可按名称调用，所以这只会缩短列表，绝不是安全设置。

## 通过 HTTP 使用时需要令牌

默认传输方式是 `stdio`，不需要令牌。Streamable HTTP 只在本机的回环地址上监听，并且始终需要 Bearer 令牌。设置细节和 Codex 配置见 [Streamable HTTP authentication](../../SECURITY.md#streamable-http-authentication)。

## 链接

由 [Jonathan R. Reed](../../AUTHORS.md) 维护。[案例介绍](https://jonathanrreed.com/projects/apple-mcps/)说明了权限和测试的工作方式。

以下为英文：[安全](../../SECURITY.md) | [故障排查](../troubleshooting.md) | [参与贡献](../../CONTRIBUTING.md) | [更新日志](../../CHANGELOG.md) | [MCP 兼容性](../mcp-compatibility.md) | [发布流程](../publishing.md) | [供 AI 智能体阅读](../../llms-install.md) | [商标声明](../../NOTICE.md)
