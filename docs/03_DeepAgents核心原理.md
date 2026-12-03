# 03｜Deep Agents 核心原理：Harness，而不是另一个模型

## 1. Deep Agents 解决什么问题

普通 Tool Calling Agent 的基本循环是：模型读消息 → 决定回答或调用工具 → 工具返回 → 模型继续。这个循环适合简单任务，但当任务需要多步规划、长上下文、专业分工、跨轮次文件管理和人工审批时，应用开发者必须自行补充大量基础设施。

Deep Agents 是建立在 LangChain Agent 和 LangGraph runtime 之上的 Agent Harness。它将复杂任务 Agent 常用的规划、文件系统、子 Agent、上下文管理、Skills、权限与中断能力整合到统一构建入口 `create_deep_agent()`。

## 2. 与 LangChain / LangGraph 的关系

| 层 | 核心职责 | 本项目中的例子 |
|---|---|---|
| LangChain | 模型、消息、Tool、Agent 基础抽象 | `ChatOpenAI`、`@tool`、`TodoListMiddleware` |
| LangGraph | 图执行、状态、Checkpoint、Streaming、Interrupt | `thread_id`、`SqliteSaver`、`Command(resume=...)` |
| Deep Agents | 更完整的复杂任务 Harness | `create_deep_agent`、Todo、Filesystem、Subagents、Skills |
| 业务应用 | 用户、会话、任务、审批、文件验收 | FastAPI、SQLite Repository、Office Services |

它们不是相互替代的三套产品。Deep Agents 建立在 LangChain 和 LangGraph 能力之上；业务应用仍需要自行设计。

## 3. `create_deep_agent()` 是装配入口

项目 `backend/app/agent/agent_factory.py` 将以下对象组合：

```python
agent = create_deep_agent(
    model=model,
    tools=registry["all"],
    system_prompt=SYSTEM_PROMPT + planning_instruction,
    middleware=[TodoListMiddleware()],
    subagents=subagents,
    backend=backend,
    skills=["/skills/"],
    memory=["/AGENTS.md", "/memories/AGENTS.md"],
    store=long_term_store,
    permissions=_filesystem_permissions(),
    interrupt_on={
        "create_word_document": True,
        "create_excel_workbook": True,
        "create_powerpoint": True,
    },
    checkpointer=get_checkpointer(),
)
```

上面不是说每个功能都由 Deep Agents 独自实现：
- `TodoListMiddleware`、Subagent 调度、Skills Middleware、Filesystem Middleware、Memory Middleware、HITL Middleware 是框架能力。
- `registry` 是本项目自己的业务工具注册中心。
- `FilesystemBackend` 是框架提供的后端实现，但根目录、路径规则由业务应用配置。
- `office_agent.sqlite3` 和输出文件登记是本项目业务层；`long_term_memory.sqlite` 是本项目选择的持久化 LangGraph Store。
- `validate_office_file()` 是本项目自定义验收逻辑。

## 4. 默认工具与可见工具

Deep Agents 会为文件系统和 Subagent 注入内置工具。`tools=` 是追加业务工具，不代表替换所有内置工具。尤其 `execute` 即使在非沙箱 Backend 下可能无法执行，也不应该因此认为它没有暴露。

本项目通过官方 `HarnessProfile` 将 `execute` 和 `delete` 从模型可见工具中排除，并关闭默认 `general-purpose` 子 Agent。注意：`excluded_tools` 是模型可见性配置，不是安全边界；真正的权限仍由 Backend、Permissions 和业务工具参数校验决定。

## 5. Deep Agents 五大精髓与项目实现映射

| 精髓 | Deep Agents 框架提供 | 本项目额外实现 |
|---|---|---|
| Planning | TodoListMiddleware / write_todos | 简单/复杂任务策略、业务任务验收 |
| 层级委派 | task 工具、Subagent 独立上下文 | 五类角色、每类工具白名单 |
| 持久化上下文 | Checkpointer、Filesystem、Memory、Skills、摘要压缩 | conversation/thread 映射、SQLite 业务库、会话工作区 |
| 动态工具编排 | 工具调用循环、可接入 MCP | 工具目录、LLM 语义检索、权限验证 |
| Guardrails / HITL | permissions、interrupt_on | 审批表、审批 API、前端审批卡片、恢复流程 |

## 6. 如何观察真实能力

学生不能只看代码里是否出现 `TodoListMiddleware` 或 `subagents=`。必须查看：
- Todo 是否出现在执行状态/事件中。
- 是否出现 `task` 工具调用和子图 namespace。
- 子 Agent 是否调用自己有权限的工具。
- Skills 是否按需读取。
- 工具调用是否产生中断，审批后是否继续。
- Checkpoint 重启后是否恢复。
- 文件是否真实生成并通过程序验收。

## 7. 版本注意

本项目锁定 `deepagents==0.7.43`。官方源码中的参数和依赖约束应以 tag `f64ab00` 为准。不要直接复制其他版本文档中尚未出现在 0.7.43 的参数。升级框架版本时，应先跑安装、API smoke test 和本项目集成测试，再调整代码。
