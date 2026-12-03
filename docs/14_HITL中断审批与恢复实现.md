# 14｜HITL 中断、审批与 Checkpoint 恢复

## 1. 为什么需要人在环

Agent 可以生成 Word、Excel、PPT，但文件可能包含敏感数据、未经确认的结论或不符合公司规范的内容。让模型自己说“我确认了”不构成真实审批。审批必须由用户在 UI 上明确点击，并由后端将决定送回原 Agent 执行状态。

## 2. Deep Agents 提供的部分

Deep Agents `create_deep_agent()` 支持 `interrupt_on`。它会装配 LangChain HumanInTheLoopMiddleware，在指定工具调用前暂停。项目配置：

```python
interrupt_on={
    "create_word_document": True,
    "create_excel_workbook": True,
    "create_powerpoint": True,
}
```

必须配合 Checkpointer，才能在中断后恢复。当前项目使用 SqliteSaver。

## 3. 应用层补充的部分

框架不会自动替业务系统创建审批卡片、保存审批历史或设计 API。本项目补充：
- approvals 数据表。
- `create_approval()`、`get_approval()`、`resolve_approval()`。
- GET pending approvals API。
- POST decision API。
- 前端批准/拒绝按钮。
- Runner `resume_approved_run()`。

## 4. 中断信息如何保存

Stream 结束后，Runner 调用：

```python
snapshot = agent.get_state(config)
for task in snapshot.tasks:
    for interrupt in task.interrupts:
        payload = interrupt.value
```

实际 payload 由 HumanInTheLoopMiddleware 生成。业务层将它序列化后存入 approvals 表，保留 thread_id 和 run_id 关联。前端只展示经过 JSON 序列化的摘要，不应该直接执行 payload 中的操作。

## 5. 为什么需要发现状态文件

工具白名单在 `tools.py` 的闭包中维护。审批中断后，后台任务结束；用户稍后批准时，Runner 可能重新创建 Agent 和工具闭包。如果只把发现状态留在 Python set 中，新的闭包会丢失本轮发现结果。

因此工具发现结果按 run_id 写入：

```text
workspaces/<conversation_id>/.tool-discovery-<run_id>.json
```

恢复同一 run 时重新读取；下一轮 run 使用不同文件，不会继承旧白名单。这是业务层为支持中断恢复做的状态持久化，不是 Deep Agents 内置功能。

## 6. 批准与拒绝

批准：

```python
Command(resume={"decisions": [{"type": "approve"}]})
```

拒绝：

```python
Command(resume={
    "decisions": [{"type": "reject", "message": "暂不允许生成该文件"}]
})
```

若一次中断包含多个 action_requests，Runner 按请求数量构造对应 decisions。审批恢复前，数据库使用条件更新确保同一 approval_id 只能被处理一次。

## 7. 正确的状态变化

```text
queued → running → waiting_approval
                         │
                 用户批准/拒绝
                         │
                         ▼
                      running
                         │
                 工具继续/拒绝结果
                         │
                  业务成果独立验收
                    │          │
                 completed   failed
```

审批通过只表示允许工具继续，不代表文件一定成功生成。工具仍可能因参数、磁盘权限或 Office 库异常失败；验收仍可能因缺少文件或文件损坏失败。

## 8. 重启恢复演练

1. 真实模式启动，提交“生成 Word 报告”。
2. 等待前端出现审批卡片。
3. 确认数据库 run 状态是 waiting_approval，Checkpoint 文件有数据。
4. 停止 FastAPI 进程，不删除 storage。
5. 重新启动 FastAPI，打开同一会话。
6. 点击批准。
7. 检查审批状态、run 状态、事件流和输出文件。
8. 检查 thread_id 未变化。

如果恢复失败，先检查 Checkpoint 数据库和依赖版本，再检查中断 payload 与 resume 决策结构。不要通过重新发送原始 prompt 来假装恢复成功。

## 9. 生产级审批还缺什么

生产系统通常还需要审批人身份、审批角色、多人会签、超时、撤回、审批理由、审计不可篡改、通知、权限变更、敏感字段脱敏和审批策略版本。当前项目只实现单机教学版的单次批准/拒绝闭环。


## 9. 跨会话共享记忆也需要审批

`/memories/AGENTS.md` 由 StoreBackend 路由到 `long_term_memory.sqlite`。因为它会影响其他 conversation/thread，Agent 更新它时使用 `FilesystemPermission(mode="interrupt")`。Runner 读取相同的 `StateSnapshot.tasks.interrupts`，审批 UI 不需要区分是 Office 工具中断还是文件权限中断；批准/拒绝后仍通过原 thread 的 `Command(resume=...)` 恢复。

课堂实验：让 Agent 将一条用户明确确认的长期项目规则写入共享 AGENTS.md，先拒绝一次，确认 Store 原内容不变；再批准一次，打开新 conversation 检查该规则是否被加载。

## 10. 共享长期记忆也需要审批

项目将 `/memories/AGENTS.md` 写权限配置为 `FilesystemPermission(mode="interrupt")`。Deep Agents 会把该文件系统权限转换为对应的中断配置，并与 `interrupt_on` 合并。这样 Agent 想更新跨 conversation 共享的长期记忆时，必须由用户批准；普通会话工作区的 `/AGENTS.md` 可以记录会话级稳定约定，而共享 Store 写入受到更严格控制。
