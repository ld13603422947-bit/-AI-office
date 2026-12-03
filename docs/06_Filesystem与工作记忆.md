# 06｜Filesystem 与工作记忆

## 1. 文件不是一种东西

本项目存在三类不同用途的文件：

1. 用户输入文件：上传到 `storage/uploads/<conversation_id>/`，作为业务证据。
2. Agent 工作文件：保存到 `storage/workspaces/<conversation_id>/`，包括计划、分析笔记、报告草稿、Skills 和上下文文件。
3. 用户交付成果：保存到 `storage/outputs/<conversation_id>/`，包括 DOCX、XLSX、PPTX。

Agent 工作文件与可下载 Office 文件必须分开。Deep Agents 内置 filesystem 工具主要操作工作区文本文件；自定义业务工具负责读取上传件和生成 Office 二进制文件。

## 2. FilesystemBackend 的 root_dir

`prepare_workspace(conversation_id)` 创建独立目录，`FilesystemBackend(root_dir=workspace, virtual_mode=True)` 将该目录映射成 Agent 的虚拟根。

示例宿主机路径：

```text
backend/storage/workspaces/6c.../
    AGENTS.md
    SESSION_SUMMARY.md
    skills/
    plans/
    analysis/
    reports/
```

Agent 看到的路径：

```text
/AGENTS.md
/SESSION_SUMMARY.md
/skills/sales-analysis/SKILL.md
/plans/plan.md
/analysis/sales-analysis.md
/reports/sales-report.md
```

使用虚拟路径后，`..` 路径穿越和逃出 root_dir 的绝对路径会被阻止。`virtual_mode=True` 是路径语义和路径边界保护，不是操作系统级沙箱，不应夸大。

## 3. 工作区结构约定

| 虚拟目录/文件 | 用途 | 写入策略 |
|---|---|---|
| `/AGENTS.md` | 当前 conversation 的规则与项目记忆 | 程序初始化；允许 Agent 更新稳定事实，不得保存密钥或敏感信息 |
| `/memories/AGENTS.md` | 跨 conversation/thread 的共享长期记忆 | StoreBackend 持久化；写入会触发人工审批 |
| `/SESSION_SUMMARY.md` | 当前 conversation 最近几轮摘要 | Runner 写入，Agent 只读 |
| `/skills/` | Skill 包 | 程序从源目录复制，只读 |
| `/plans/` | 计划草稿、阶段记录 | 允许写入 |
| `/analysis/` | 数据分析中间材料 | 允许写入 |
| `/reports/` | 报告草稿和辅助文档 | 允许写入 |

`FilesystemPermission` 先允许业务工作目录和当前会话 `/AGENTS.md` 写入，再对 `/memories/AGENTS.md` 设置 `mode="interrupt"`，随后禁止 Skill 与 Runner 管理的摘要文件写入，最后拒绝其他路径写入。规则按先匹配原则处理。共享记忆写入会进入 HITL 审批，而不是静默修改其他 conversation 可见的内容。

## 4. Memory 与 Checkpointer 的区别

| 机制 | 保存内容 | 典型位置 | 是否自动等于长期记忆 |
|---|---|---|---|
| Checkpointer | LangGraph Agent state、消息和中断状态 | `agent_checkpoints.sqlite` | 否，主要恢复线程状态 |
| 业务消息表 | 前端展示的用户/助手消息 | `office_agent.sqlite3` | 否，主要是业务记录 |
| Filesystem | 计划、分析、草稿、会话文件 | workspace | 当前 conversation 内复用 |
| AGENTS.md Memory | 启动时注入的会话规则 | workspace/AGENTS.md | 会话级记忆 |
| StoreBackend Memory | 启动时注入的共享长期规则 | long_term_memory.sqlite | 跨 conversation/thread 复用；写入需要 HITL 批准 |
| SESSION_SUMMARY.md | 最近任务摘要 | workspace | 可读摘要，不是 Checkpoint |

本版本使用两层 AGENTS.md：当前会话 `/AGENTS.md` 保存在 FilesystemBackend 工作区；跨会话 `/memories/AGENTS.md` 通过 StoreBackend 保存到独立 `long_term_memory.sqlite`。Store 的 namespace 使用 `MEMORY_SCOPE_ID`。由于当前教学项目没有登录系统，默认 `local_user` 仅适合单用户本地环境；生产环境必须从认证上下文获取 user_id / tenant_id，并确保 namespace 隔离。不能让不同企业用户共用同一长期记忆。当前 SqliteStore 未配置向量索引，因此这是跨会话持久化文件记忆，不是向量语义检索系统。

## 5. 上下文工程

上下文工程的目标不是把所有历史都塞进 Prompt，而是选择当前任务需要的信息：
- 系统提示词：稳定角色、规则和交付边界。
- AGENTS.md：会话级背景与工作规则。
- Skills：任务需要时才加载领域流程。
- 文件系统：保存较长的中间结果，避免反复复制进消息。
- Checkpointer：恢复 Agent 线程状态。
- SESSION_SUMMARY：帮助同一 conversation 后续轮次快速找到历史结果。
- StoreBackend：在不同 conversation/thread 之间复用经过确认的长期约定；当前按文件读取，不进行向量召回。
- Subagent：隔离专业子任务上下文。
- Deep Agents Summarization：框架层面的对话上下文压缩。

## 6. 教学验证

1. 第一次运行后打开 workspace，查看 Agent 写入了哪些文件。
2. 第二轮要求“修改上一轮报告”，观察是否读取旧报告。
3. 重启 FastAPI，再打开原 conversation，检查 thread_id 是否不变。
4. 创建新 conversation，检查其 workspace 是否独立，不能读取旧会话工作区，但能读取 `/memories/AGENTS.md` 中的共享长期约定。
5. 在会话 A 记录一条用户确认的长期项目约定，在会话 B 验证能否读取；检查不同 MEMORY_SCOPE_ID 是否隔离。
5. 故意让 Agent 写 `/skills/...` 或 `/../../.env`，检查权限和路径保护。
