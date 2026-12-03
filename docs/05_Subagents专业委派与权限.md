# AI Office Agent 2.2 — Deep Agents 

> 一个面向真实日常办公任务的连续对话式智能体项目。项目重点不是堆叠框架 API，而是让学生理解 Deep Agents 的 Planning、Subagents、Filesystem / Context Engineering、Skills、工具编排与 Human-in-the-loop 如何组合成可交付的业务系统。

## 1. 项目定位

AI Office Agent 面向“分析资料—形成结论—生成 Office 文件—持续修改—人工确认—交付验收”的办公闭环。用户通过 Vue3 页面提交自然语言任务、上传文件，并在同一个会话中持续追问、修改上一轮成果。

本项目包含两种运行模式：

模式

作用

能否验证 Deep Agents

`demo`

验证前端、FastAPI、SQLite、SSE、文件生成/下载链路

**不能**，不调用 LLM

`deepagents`

调用 DeepSeek + Deep Agents，执行规划、委派、文件工作、Skills、审批和验收

**可以**，需要真实模型 API Key

不要把 Demo 模式生成一个 DOCX 误认为 Deep Agents 已经执行了任务规划或 Subagent 委派。

## 2. 2.2 对五大精髓的落地

### 2.1 Planning：规划与执行

-   `TodoListMiddleware()` 显式启用 `write_todos`。
-   `runner.classify_task_complexity()` 是业务侧轻量复杂度策略，只决定提示词强调程度；它不是 Planner，也不代替模型制定计划。
-   复杂任务要求主 Agent 创建 Todo、逐项更新、失败后调整；简单任务允许直接回答。

### 2.2 Subagents：层级委派与上下文隔离

-   主 Agent 可通过 `task` 工具委派给五个专业 Subagent：数据分析、文档、PPT、会议审查、研究。
-   每个角色只接收自己的业务工具集合；框架自动添加的通用子 Agent 被关闭，避免出现未审查的第六个角色。
-   主 Agent 负责规划、委派、汇总；Subagent 负责专业子任务。实际是否委派必须从执行事件/Trace 验证，不能只看配置。

### 2.3 Persistent Memory / Context Engineering

-   `conversation_id`：业务会话 ID。
-   `thread_id`：LangGraph Checkpointer 线程 ID，持久化映射在业务数据库。
-   `run_id`：一轮任务 ID。
-   `agent_checkpoints.sqlite`：保存 Agent 状态；`office_agent.sqlite3`：保存业务消息、任务、事件、上传件和审批；`long_term_memory.sqlite`：保存跨会话共享记忆。
-   `FilesystemBackend`：每个会话独立工作区，使用 `virtual_mode=True`，虚拟路径 `/plans/`、`/analysis/`、`/reports/`、`/skills/`。
-   `StoreBackend + CompositeBackend`：`/memories/` 路由到 `long_term_memory.sqlite`，支持跨 conversation/thread 的持久化共享记忆；当前是文件型长期记忆，不启用向量语义检索。
-   `AGENTS.md` 和 `/memories/AGENTS.md` 通过 `memory=[...]` 在新 Agent 线程启动时注入；`SESSION_SUMMARY.md` 由 Agent 每轮通过文件工具读取最新内容。它们都不是 Checkpointer。
-   当前 `MEMORY_SCOPE_ID=local_user` 是单用户教学命名空间；生产环境必须从认证身份推导 user/tenant namespace，不能让不同用户共享。
-   `SESSION_SUMMARY.md` 写入前对常见 Key/Token/密码格式做基础脱敏，但不构成完整 DLP；不要把真实凭据发送给模型。
-   Deep Agents 自带上下文压缩/摘要能力；项目的 `SESSION_SUMMARY.md` 是业务工作摘要，两者职责不同。

### 2.4 Dynamic Tool Discovery：动态工具发现与编排

-   `tools.py` 建立工具注册目录，工具元数据包含名称、说明、角色分组和参数 Schema。
-   `discover_office_capabilities()` 调用当前模型，按自然语言任务语义从工具说明中选择候选工具，不使用硬编码同义词 `ALIASES`。
-   `tool_registry.py` 负责解析模型选择结果、去重并校验工具白名单。
-   每个业务工具执行前再次验证“当前角色有权限 + 本轮已发现”，未发现或越权调用会被拒绝。
-   这是**应用层语义工具注册中心**。MCP 是工具连接协议，不等于自动发现/动态加载系统；本版本不宣称已实现任意 MCP Server 自动安装。

### 2.5 Guardrails / Human-in-the-loop

-   `FilesystemBackend(virtual_mode=True)` 限制虚拟路径在当前会话工作区内；`FilesystemPermission` 控制 Agent 内置文件工具的写入范围。
-   `HarnessProfile` 排除 `execute` 和 `delete`，并关闭默认通用 Subagent。
-   自定义业务工具独立检查会话上传目录、输出目录、文件名和工具权限。FilesystemPermission 不会自动保护自定义 Python 工具。
-   `interrupt_on` 对 DOCX/XLSX/PPTX 生成工具启用人工审批；`FilesystemPermission(mode="interrupt")` 对跨会话共享记忆写入启用审批。审批通过/拒绝后，后端通过 `Command(resume=...)` 恢复原 Checkpoint。
-   这是教学版审批闭环，不等于生产级多级审批、审计签名或企业 IAM。

## 3. 业务闭环

```text
Vue3 用户提交任务和文件
        │
        ▼
FastAPI 创建 conversation/run，登记上传文件
        │
        ▼
Deep Agents 主 Agent 恢复 thread_id
        │
        ├── Planning：复杂任务建立 Todo
        ├── Tool Discovery：语义发现本轮能力
        ├── Subagents：按专业角色委派
        ├── Filesystem / Skills：保存工作材料、按需读取技能
        └── Office Tool：生成 Word / Excel / PPT
                       │
                       ▼
                 interrupt_on 暂停
                       │
              前端显示人工审批卡片
                       │
              批准 / 拒绝后恢复原线程
                       │
                       ▼
             独立业务验收与文件重新打开
                       │
                       ▼
              结果入库、SSE 事件、前端交付
```

## 4. 项目目录

```text
AI_Office_Agent_2.2/
├── backend/
│   ├── app/
│   │   ├── agent/          # Agent 组装、Runner、Checkpointer、长期 Store、工具注册中心
│   │   ├── api/            # FastAPI 会话、消息、审批、文件和 SSE 接口
│   │   ├── services/       # SQLite Repository、文件解析、Office 生成与验收
│   │   ├── config.py
│   │   └── database.py
│   ├── skills/             # 三个可按需加载的 Skill
│   ├── sample_data/        # 带区域、产品、渠道、销售额、毛利润等维度的样例数据
│   ├── tests/              # Office 文件、经营指标、工具白名单、验收规则测试
│   ├── requirements.txt
│   └── .env.example
├── frontend/               # Vue3 + Vite + Element Plus
├── docs/                   # 18 份详细教学文档
├── scripts/                # Windows PowerShell 启动/测试脚本
├── TEACHING_GUIDE.md
├── VALIDATION_REPORT.md
└── CHANGELOG.md
```

## 5. 环境要求与依赖版本

-   Python 3.11 或 3.12（推荐 3.11）。
-   Node.js 20 LTS 或更高的兼容 LTS 版本。
-   DeepSeek API Key（仅真实 Agent 模式需要）。
-   Windows PowerShell / macOS Terminal / Linux Shell。

本项目固定 `deepagents==0.7.43`。根据该版本官方 `pyproject.toml`，其依赖要求包括 `langchain>=1.5.2`、`langchain-core>=1.8.5`、`langgraph>=1.2.24`。因此不能再使用原 2.1 的 LangChain 1.1.0 / LangGraph 1.0.5 组合。官方发布源码：[https://github.com/langchain-ai/deepagents/blob/f64ab00/libs/deepagents/pyproject.toml](https://github.com/langchain-ai/deepagents/blob/f64ab00/libs/deepagents/pyproject.toml)。

## 6. Windows 安装

在项目根目录打开 PowerShell：

```powershell
cd backend
py -3.11 -m venv .venv
..venvScriptsActivate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
```

修改 `backend/.env`：

```ini
AGENT_MODE=demo
MEMORY_SCOPE_ID=local_user
DEEPSEEK_API_KEY=
DEEPSEEK_MODEL=deepseek-chat
DEEPSEEK_BASE_URL=https://api.deepseek.com
TAVILY_API_KEY=
FRONTEND_ORIGIN=http://localhost:5173
MAX_UPLOAD_MB=20
```

先使用 `AGENT_MODE=demo` 验证业务服务。真实模型运行前，填入 Key 并将模式改为：

```ini
AGENT_MODE=deepagents
DEEPSEEK_API_KEY=你的真实API_KEY
```

安装成功后检查版本和依赖一致性：

```powershell
python -c "import deepagents, langchain, langgraph; print('deepagents', deepagents.__version__); print('langchain', langchain.__version__); print('langgraph', langgraph.__version__)"
pip check
```

## 7. 启动项目

终端一：

```powershell
cd backend
..venvScriptsActivate.ps1
uvicorn app.main:app --reload --port 8000
```

终端二：

```powershell
cd frontend
npm install
npm run dev
```

浏览器打开 [http://localhost:5173](http://localhost:5173)。后端健康检查：[http://localhost:8000/api/health](http://localhost:8000/api/health)。

## 8. 运行测试

```powershell
cd backend
..venvScriptsActivate.ps1
python -m pytest -q
```

必须使用 `python -m pytest`，确保当前 `backend` 目录加入 Python 模块搜索路径。

测试覆盖：

-   DOCX / XLSX / PPTX 生成和重新打开。
-   经营指标、区域/产品维度汇总与缺失字段处理。
-   语义工具选择 JSON 解析、工具白名单和本轮发现校验。
-   “把上次报告制作成 PPT”只要求本轮 PPTX，不误要求重新生成 DOCX。
-   旧版 2.1 数据库迁移、thread_id 补齐、文件大小字段迁移和审批单次处理。

## 9. 推荐课堂演示

使用 `backend/sample_data/sales_sample.csv`：

1.  上传 CSV，要求分析总销售额、毛利润、毛利率、区域/产品/渠道表现。
2.  观察主 Agent 是否创建 Todo，是否委派 `data-analyst`。
3.  让 Agent 生成 Word 经营分析报告，观察前端审批卡片。
4.  批准后，观察 Checkpoint 恢复、DOCX 工具执行和文件验收。
5.  在同一会话输入“把刚才的报告制作成 PPT”，观察 `presentation-specialist` 是否被委派。
6.  批准 PPT 生成，下载 PPTX 并重新打开。
7.  重启后端，再打开同一会话，继续修改 PPT，验证 Checkpointer 恢复。
8.  在会话 A 保存一条用户确认的长期项目约定，创建会话 B 验证共享 Store 记忆可读取，同时确认 B 无法读取 A 的会话工作区。

## 10. 重要限制

1.  当前教学版本是单机单进程示例；SQLite Checkpointer 通过进程内锁串行化。生产部署需重新设计连接池、任务队列、分布式锁和多租户隔离。
2.  当前 API 没有用户认证；会话 ID 不是身份验证。`MEMORY_SCOPE_ID=local_user` 会让本地实例中的会话共享长期记忆，仅适合单用户教学，不可直接暴露公网。生产环境必须使用认证 user_id/tenant_id 隔离 Store namespace。
3.  `FilesystemBackend` 是受控工作区文件后端，不是操作系统级沙箱；本项目已禁用 Shell 工具，但仍应使用可信输入。
4.  DeepSeek 的工具调用能力和 API 参数兼容性需以实际账号、模型和服务端响应验证。
5.  Demo 模式只验证 Web/文件链路；不能验证 LLM 语义发现、规划、Subagent 或 Skills。
6.  本项目的验收是文件容器格式与交付类型检查，不代表报告中的每个业务结论都已经经过人工事实核验。

## 11. 文档阅读顺序

建议按 `docs/01` 到 `docs/18` 阅读。课堂授课顺序、每讲演示任务和验收问题见 `TEACHING_GUIDE.md`。