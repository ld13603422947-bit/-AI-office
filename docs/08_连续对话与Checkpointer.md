# 08｜连续对话与 Checkpointer

## 1. 连续对话的定义

连续对话不是把前端所有聊天记录拼成一个超长 Prompt。正确方式是：同一业务会话始终使用同一个 LangGraph `thread_id`，每一轮只传入本轮新增消息，由 Checkpointer 恢复之前的 Agent 状态。

## 2. 三个 ID

- `conversation_id`：前端会话与业务数据主键。
- `thread_id`：LangGraph Checkpointer 的线程键。创建 conversation 时保存为 `office:<conversation_id>`。
- `run_id`：一次发送消息所创建的单轮任务键。

例子：同一个 conversation 可以有 run-1、run-2、run-3，但这三轮都使用同一个 thread_id。

## 3. 为什么需要两个 SQLite 数据库

### 业务数据库 `office_agent.sqlite3`

保存：conversations、messages、runs、events、files、approvals。
它服务于产品界面、任务管理、审批和审计。

### Checkpointer 数据库 `agent_checkpoints.sqlite`

由 `SqliteSaver` 管理，保存 LangGraph Agent state、消息历史和 interrupt 状态。它服务于 Agent 执行恢复。

### 长期记忆数据库 `long_term_memory.sqlite`

由 `SqliteStore` 管理，Deep Agents 的 `StoreBackend` 将 `/memories/` 路由到该 Store，保存跨 thread 的 AGENTS.md。它不是消息历史，也不是 Checkpoint。

业务消息表并不能还原 Agent 的内部 Todo、工具调用和图执行状态；Checkpointer 也不适合直接用来渲染前端会话列表。因此三类存储分开。

## 4. 线程映射

创建业务会话时：

```python
conversation_id = str(uuid4())
thread_id = f"office:{conversation_id}"
```

每轮运行时：

```python
config = {"configurable": {"thread_id": conversation["thread_id"]}}
agent.stream(
    {"messages": [HumanMessage(content=prompt)]},
    config=config,
    stream_mode="updates",
    subgraphs=True,
)
```

不要在第二轮把全部业务消息表历史再次传入 `messages`，否则会重复历史、增加 Token，并可能破坏消息状态管理。

## 5. 审批中断后的恢复

1. `interrupt_on` 在生成 Office 文件工具执行前暂停。
2. Runner 从 `agent.get_state(config).tasks[*].interrupts` 读取中断信息。
3. 业务数据库创建 approval 记录，run 状态变为 `waiting_approval`。
4. 用户点击批准或拒绝。
5. Runner 使用相同 thread_id 和 `Command(resume=...)` 恢复。
6. 只有批准时，工具才继续执行；拒绝时 Agent 收到拒绝结果并决定后续回复。

恢复时不能创建新的 thread，也不能重新发送原始用户消息。否则就不是恢复原任务，而是另起一个新任务。

## 6. 服务重启后恢复

需要同时满足：
- `office_agent.sqlite3` 未丢失，conversation_id 到 thread_id 映射仍存在。
- `agent_checkpoints.sqlite` 未丢失。
- 当前 conversation workspace 未丢失，历史成果与会话 AGENTS.md/摘要仍存在。
- `long_term_memory.sqlite` 未丢失，跨会话共享的 `/memories/AGENTS.md` 仍存在。
- 使用相同 Deep Agents 版本和兼容的状态 Schema。

Checkpointer 的状态结构可能随框架升级而变化。升级依赖时应先做 Checkpoint 迁移/兼容测试，不要直接覆盖旧数据库。

## 7. 并发控制

`create_run_if_idle()` 使用 SQLite `BEGIN IMMEDIATE`，将“检查活动任务 + 插入 run”放在一个写事务中。`waiting_approval` 也视为活动状态，防止用户在 Agent 等审批时又向同一线程发送新消息。

Checkpointer 的 SQLite 连接由进程内锁串行化。该方式适用于本地单进程教学，不适用于多 worker、多实例生产环境。生产环境应使用支持并发的 Checkpointer、连接池、任务队列和分布式锁。

## 8. 验证实验

1. 创建 conversation A，发送第一轮消息。
2. 记录数据库中的 thread_id。
3. 发送第二轮消息，确认 thread_id 未变化。
4. 创建 conversation B，确认 thread_id 不同。
5. 重启 FastAPI，打开 A，继续修改上一轮成果。
6. 对文件生成发起审批，重启服务后再批准，检查能否恢复原 interrupt。
