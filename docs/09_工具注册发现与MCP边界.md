# 09｜工具注册、语义发现与 MCP 边界

## 1. 为什么需要工具注册中心

当业务工具数量增加时，不能把几十个工具的长描述无差别塞给所有 Agent。不同角色需要不同工具，主 Agent 还需要根据当前任务决定要用哪些能力。因此项目增加应用层 Tool Registry。

## 2. 工具目录数据

`tools.py` 创建业务工具对象，并为每个工具登记：
- `name`：稳定工具 ID。
- `description`：自然语言用途描述。
- `group`：角色分组，例如 data、documents、presentations、research。
- `input_schema`：工具参数 Schema。

目录元数据是模型进行语义选择的候选集合；它不是可执行代码。

## 3. 语义发现流程

```text
任务描述
   │
   ▼
discover_office_capabilities(task_description)
   │
   ▼
当前 LLM 阅读工具名称、描述和参数 Schema
   │
   ▼
输出 JSON：tools + reason
   │
   ▼
parse_tool_selection()
   │
   ├── JSON 解析
   ├── 去重
   ├── 最多保留候选数
   └── 只保留当前角色白名单中的名称
   │
   ▼
记录本轮 discovered_tools
   │
   ▼
业务工具执行前 assert_tool_access()
```

这不是硬编码关键词映射。模型根据工具说明做语义选择；程序对模型输出做白名单校验。即使模型返回不存在的工具名，也不会执行任意 Python 函数。

## 4. 为什么发现与执行分开

“模型认为某工具适合”不等于“它有权执行”。因此每个工具执行前都检查：
1. 工具是否属于当前角色允许的工具集合。
2. 工具是否在本轮语义发现结果中。
3. 参数是否满足工具 Schema。
4. 文件是否属于当前 conversation。
5. 输出路径是否在当前会话 outputs 目录。

工具发现状态按 run_id 暂存，以便 HITL 中断后重新创建 Agent 时恢复本轮工具白名单。新 run 使用新的状态文件，不继承上一轮的发现结果。

## 5. 主 Agent 与 Subagent 的发现范围

主 Agent 看到全部业务工具目录；data-analyst 只看到数据工具目录；document-specialist 只看到文档工具目录；presentation-specialist 只看到 PPT 工具目录；research-specialist 只看到研究相关工具目录。

即使某个 Subagent 通过其他渠道知道了 `create_powerpoint` 名称，也不能从它的工具列表中调用未授予的工具。

## 6. MCP 是什么，不是什么

MCP（Model Context Protocol）定义客户端与工具/资源/Prompt Server 之间的标准化连接方式。它解决工具服务如何暴露和调用的问题。

MCP 本身不等于：
- 根据自然语言语义检索所有工具。
- 自动决定哪个工具最适合任务。
- 自动加载/卸载任意 MCP Server。
- 自动完成工具权限审核。

真实动态 MCP 工具发现通常还需要 MCP Client、Server Registry、能力元数据索引、语义检索、权限策略、连接管理和审计。2.2 当前实现本地 Python 工具注册中心与 LLM 语义发现，不宣称已实现完整 MCP 动态发现。

## 7. 工具路由失败怎么办

- 模型没有返回 JSON：记录 `tool_discovery_error`，要求缩小任务描述或重试。
- 返回未知工具：解析器过滤未知名称。
- 返回空数组：Agent 应向用户说明当前没有匹配能力，不得臆造工具。
- 工具不在角色白名单：拒绝执行。
- 工具已发现但参数错误：由 Tool Schema 或工具业务校验返回错误。

## 8. 教学实验

1. 让学生新增一个 `summarize_meeting` 工具并写入工具目录。
2. 不修改同义词表，只修改工具描述。
3. 用“提取会议决议和责任人”的自然语言任务，让模型选择该工具。
4. 让模型返回一个不存在的工具名，确认白名单过滤。
5. 让 data-analyst 尝试选择 PPT 工具，确认角色范围限制。
