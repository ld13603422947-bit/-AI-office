"""Deep Agents 组装入口：把框架能力、业务工具和会话边界组合成一个 Agent。

课堂上应把本文件看作“装配中心”，而不是业务逻辑本身：
- Planning：TodoListMiddleware 提供 write_todos；是否启用由本轮复杂度策略指导。
- Delegation：主 Agent 通过 task 工具委派给专业 Subagent；每个 Subagent 只获得最小业务工具集。
- Context engineering：FilesystemBackend 是会话工作区；StoreBackend 是跨会话长期记忆；memory 注入两份 AGENTS.md；SESSION_SUMMARY.md 每轮按需读取。
- Skills：skills 使用 Backend 根目录下的虚拟路径 /skills/，不是宿主机绝对路径。
- HITL：interrupt_on 对 Office 成果生成工具设置中断，必须配置 Checkpointer 才能恢复。
- Guardrails：permissions 限制 Agent 内置文件工具的写入目录；业务工具本身也做会话路径校验。

注意：FilesystemPermission 约束的是 Deep Agents 内置 filesystem 工具，不会自动保护自定义 Python 工具。
所以自定义工具仍必须在 tools.py 中自行校验路径、会话 ID 和参数。
"""

from pathlib import Path
from shutil import copytree

from langchain_openai import ChatOpenAI
from langchain.agents.middleware import TodoListMiddleware
from deepagents import (
    create_deep_agent,
    GeneralPurposeSubagentProfile,
    HarnessProfile,
    register_harness_profile,
)
from deepagents.backends import CompositeBackend, FilesystemBackend, StoreBackend
from deepagents.middleware.filesystem import FilesystemPermission

from app.config import settings, WORKSPACE_DIR, SKILLS_SOURCE_DIR
from app.agent.tools import build_office_tools
from app.agent.checkpointer import get_checkpointer
from app.agent.persistent_store import get_long_term_store, MEMORY_NAMESPACE

# 系统提示词定义 Agent 的业务边界和执行规约；它是行为指引，不是权限安全边界。
SYSTEM_PROMPT = """你是智办公 AI Office Agent，负责围绕一个持续的办公目标完成任务。

执行原则：
1. 先理解交付目标，再检查会话文件和工作记忆；不清楚的关键口径必须询问，不得猜测。
2. 复杂任务先用 write_todos 建立计划；完成一项就更新一项；失败时说明原因、调整计划并重试。
3. 根据专业领域委派给 data-analyst、document-specialist、pdf-document-specialist、presentation-specialist、meeting-review-specialist 或 research-specialist。
3.1 如果本轮会话包含 PDF，且任务涉及阅读、摘要、提取、审查或分析 PDF，必须先通过 task 工具委派给 pdf-document-specialist；主 Agent 负责统筹和整合，不得跳过专业委派。
4. 主 Agent 使用业务工具前，先调用 discover_office_capabilities(task_description) 进行语义发现；工具调用必须来自发现结果。
5. 需要生成或修改 Office 文件时，等待人工审批后才会真正执行工具；不得绕过审批。
6. 每轮开始读取 /AGENTS.md、/memories/AGENTS.md 和 /SESSION_SUMMARY.md；同一会话复用前轮成果，跨会话只复用共享记忆中明确确认的稳定约定。
7. 工作区 Markdown 是 Agent 中间材料；DOCX/XLSX/PPTX 才是可下载交付物。两者不能混淆。
8. 只将稳定的项目事实、用户确认的口径和长期有效约定写入 AGENTS.md 或 /memories/AGENTS.md；不得保存 API Key、密码、个人敏感信息或一次性任务细节。跨会话共享记忆写入会触发人工审批。
9. 不得编造数字、引用来源或声称文件已生成；所有关键计算必须由数据工具执行。
10. 合同审查仅提供风险提示与原文依据，必须标注由专业人员复核。
11. 最终回复说明：做了什么、依据哪些文件、生成哪些成果、哪些事项待审批/待确认、有哪些限制。
"""

# 显式声明六个业务专家。每个角色只接收其职责所需工具，避免“全员全权限”。
# 专家角色配置表：每个 Subagent 的职责描述和系统提示词在这里集中管理。
SUBAGENT_SPECS = [
    {
        "name": "data-analyst",
        "description": "CSV/XLSX 数据质量、指标口径、区域/产品/渠道分组、趋势与异常分析。",
        "system_prompt": "你是企业数据分析师。先检查字段与缺失值，再用分析工具计算。必须报告计算口径、数据范围和局限，不得凭语言模型心算业务指标。",
    },
    {
        "name": "document-specialist",
        "description": "读取办公材料、撰写正式 Word 报告、整理结论和行动计划。",
        "system_prompt": "你是企业文档专家。区分事实、推断和建议；先读已有材料；正式报告结构清晰、结论有证据。生成 DOCX 前等待人工审批。",
    },
    {
        "name": "pdf-document-specialist",
        "description": "专门处理用户上传的 PDF：读取 PDF 全文、提取章节与关键事实、总结、审查、提取表格文本和风险点，并提供原文依据。",
        "system_prompt": "你是 PDF 文档分析专家。收到主 Agent 委派后，第一步调用 discover_office_capabilities，描述任务为读取和分析用户上传的 PDF；随后调用 list_uploaded_files 确认文件，再调用 read_uploaded_file 读取 PDF。围绕用户目标输出结构化分析，区分原文事实、推断和建议。引用关键结论时尽量保留页码/章节线索；扫描版或无文本 PDF 要明确说明 OCR 限制，绝不编造内容。你只负责 PDF 专项分析，不直接生成最终 Office 成果，向主 Agent 返回证据和结论。",
    },
    {
        "name": "presentation-specialist",
        "description": "将已确认的分析和报告转成可编辑 PPTX。",
        "system_prompt": "你是商务演示专家。先读取报告和分析文件，形成有逻辑的故事线；每页观点明确、文字精炼；生成 PPTX 前等待人工审批。",
    },
    {
        "name": "meeting-review-specialist",
        "description": "会议纪要、需求文档、合同材料的结构化审查。",
        "system_prompt": "你是会议与业务审查专家。提取议题、决议、负责人、截止时间和风险；合同审查必须引用原文并声明需要专业人员复核。",
    },
    {
        "name": "research-specialist",
        "description": "联网研究、公开资料收集、竞品调研和来源整理。",
        "system_prompt": "你是研究专家。仅当联网搜索工具实际可用时进行实时研究；记录来源标题、URL、摘要和访问限制，区分事实与推断。",
    },
]


# 教学提示：为 conversation 建立独立工作区；理解“会话隔离目录”和 Agent 看到的虚拟文件路径。
def prepare_workspace(conversation_id: str) -> Path:
    """建立会话工作区并初始化 Skill 和上下文文件。

    FilesystemBackend 的 root_dir 指向这个目录。Agent 看到的是 /skills/、/reports/ 等虚拟路径，
    不是 Windows 盘符或整个项目目录。Skills 源目录在项目内，复制到会话目录后可独立读取。
    """
    workspace = (WORKSPACE_DIR / conversation_id).resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    skills_target = workspace / "skills"
    if not skills_target.exists():
        copytree(SKILLS_SOURCE_DIR, skills_target, dirs_exist_ok=True)
    for folder in ("plans", "analysis", "reports"):
        (workspace / folder).mkdir(exist_ok=True)
    agents_file = workspace / "AGENTS.md"
    if not agents_file.exists():
        agents_file.write_text(
            "# 当前会话工作区规则\n\n"
            "- 本目录只属于当前 conversation，不得访问其他会话目录。\n"
            "- 新成果使用新文件名，不覆盖历史版本。\n"
            "- 中间计划写入 /plans/，数据分析写入 /analysis/，正式报告放入 /reports/。\n"
            "- 用户上传的原始文件通过业务工具读取，不要猜测其磁盘路径。\n"
            "- 继续修改前先读取 SESSION_SUMMARY.md 和相关成果文件。\n",
            encoding="utf-8",
        )
    summary = workspace / "SESSION_SUMMARY.md"
    if not summary.exists():
        summary.write_text("# 会话工作摘要\n\n尚无历史任务。\n", encoding="utf-8")
    return workspace


# 教学提示：集中声明 Deep Agents 内置文件工具的写权限；自定义 Python 工具仍需自行做路径校验。
def _filesystem_permissions():
    """定义 Agent 内置文件工具的最小写权限。

    规则按声明顺序匹配：会话工作目录允许写入；共享长期记忆写入触发 HITL；
    Skills 和 Runner 管理的摘要禁止写入；最后拒绝其他路径。
    read 未命中规则时仍可读取当前 Backend 工作区；上传目录不属于 Backend root。
    """
    return [
        # Agent 可以把稳定的项目约定写入当前会话 AGENTS.md，作为后续轮次的会话级记忆。
        FilesystemPermission(
            operations=["write"],
            paths=["/plans/**", "/analysis/**", "/reports/**", "/AGENTS.md"],
            mode="allow",
        ),
        # 跨会话共享记忆影响其他 conversation，因此必须人工审批后才能写入 StoreBackend。
        FilesystemPermission(
            operations=["write"], paths=["/memories/AGENTS.md"], mode="interrupt"
        ),
        # Skills 是只读专业知识包；SESSION_SUMMARY.md 由 Runner 管理，避免 Agent 与业务层同时写入。
        FilesystemPermission(
            operations=["write"],
            paths=["/skills/**", "/SESSION_SUMMARY.md"],
            mode="deny",
        ),
        # 最后一条兜底拒绝：只允许上述明确列出的工作区位置写入。
        FilesystemPermission(operations=["write"], paths=["/**"], mode="deny"),
    ]


# 教学提示：这是 Agent 装配中心，依次组装模型、Backend、长期记忆、工具、Subagents、Skills、HITL 和 Checkpointer。
def create_office_agent(
    conversation_id: str,
    run_id: str,
    complexity: str = "complex",
    has_pdf: bool = False,
):
    """创建一个绑定会话上下文的 Deep Agent；has_pdf 用于启用本轮 PDF 强制委派策略。"""
    if not settings.deepseek_api_key:
        raise RuntimeError("缺少 DEEPSEEK_API_KEY；请在 backend/.env 中配置")

    model = ChatOpenAI(
        model=settings.deepseek_model,
        api_key=settings.deepseek_api_key,
        base_url=settings.deepseek_base_url,
        temperature=0.2,
        timeout=120,
        max_retries=2,
    )
    workspace = prepare_workspace(conversation_id)
    # virtual_mode=True 让 Agent 只能使用工作区虚拟路径，避免通过绝对路径或 ../ 逃出 root_dir。
    # 这不是操作系统级沙箱；本项目仅用于本地可信教学环境，生产多租户应改用 State/Store/Sandbox Backend。
    # 默认文件系统仅保存当前 conversation 的工作材料；/memories/ 路由到跨会话 SQLite Store。
    # CompositeBackend 将两种生命周期分开：/plans、/analysis、/reports 是会话级；/memories 是长期级。
    # 默认 Backend 管理当前会话文件；长期记忆由下面的 StoreBackend 单独承载。
    filesystem_backend = FilesystemBackend(root_dir=str(workspace), virtual_mode=True)
    long_term_store = get_long_term_store()
    # StoreBackend 把 /memories/ 虚拟路径映射到 SQLite Store，实现跨会话持久化。
    shared_memory_backend = StoreBackend(
        namespace=lambda _runtime: MEMORY_NAMESPACE,
        store=long_term_store,
    )
    # CompositeBackend 根据虚拟路径前缀分流：普通路径走会话文件系统，/memories/ 走长期 Store。
    backend = CompositeBackend(
        default=filesystem_backend,
        routes={"/memories/": shared_memory_backend},
    )

    # 复杂度策略只决定本轮提示词强调程度；任务计划本身仍由 Agent 结合上下文动态生成。
    planning_instruction = (
        "本轮被业务层识别为复杂任务：必须先调用 write_todos，按阶段拆解并持续更新状态。"
        if complexity == "complex"
        else "本轮被业务层识别为简单任务：直接完成，不要为了展示功能而强行创建 Todo；若执行中发现任务扩展，再建立计划。"
    )
    # 工具注册先于 Agent 创建：这里取得主 Agent 与各专家角色的独立工具清单。
    registry = build_office_tools(conversation_id, run_id, model)
    # 角色工具映射体现最小权限原则：专家只拿到完成职责所需的业务工具。
    role_tools = {
        "data-analyst": registry["data"],
        "document-specialist": registry["documents"],
        "presentation-specialist": registry["presentations"],
        "meeting-review-specialist": registry["documents"],
        # PDF 专家只获得文件清单和读取工具，不拥有生成 Office 文件的权限。
        "pdf-document-specialist": registry["pdf_documents"],
        "research-specialist": registry["research"],
    }
    # Skills 也按角色最小化分配。主 Agent 拥有总目录，子 Agent 只加载完成子任务需要的 Skill。
    # Skills 路径相对于 FilesystemBackend root_dir，必须是 POSIX 虚拟路径。
    # Skill 也按角色分配，避免把所有领域知识一次性塞进每个子 Agent 上下文。
    role_skills = {
        "data-analyst": ["/skills/sales-analysis/"],
        "document-specialist": ["/skills/business-report/"],
        "presentation-specialist": ["/skills/ppt-design/"],
        "meeting-review-specialist": ["/skills/business-report/"],
        "pdf-document-specialist": ["/skills/business-report/"],
        "research-specialist": [],
    }
    subagents = []
    for spec in SUBAGENT_SPECS:
        item = dict(spec)
        item["tools"] = role_tools[spec["name"]]
        if role_skills[spec["name"]]:
            item["skills"] = role_skills[spec["name"]]
        subagents.append(item)

    # ChatOpenAI 将 DeepSeek 的 OpenAI 兼容接口报告为 openai provider。
    # 显式关闭框架自动添加的 general-purpose，避免出现第六个权限边界不清的通用子 Agent；
    # 同时从模型可见工具中排除 execute/delete。注意 excluded_tools 是可见性配置，不是安全边界。
    # 显式关闭框架自动通用子 Agent，避免出现未纳入角色权限设计的额外 Agent。
    register_harness_profile(
        "openai",
        HarnessProfile(
            excluded_tools=frozenset({"execute", "delete"}),
            general_purpose_subagent=GeneralPurposeSubagentProfile(enabled=False),
        ),
    )

    # 生成 Office 文件是一个可见、可审批的业务动作。Checkpointer 保证中断后能从原位置恢复。
    # 最终组装：所有配置在这里交给 Deep Agents，返回可执行的 Agent Graph。
    pdf_routing_instruction = (
        "\n\n【本轮强制 PDF 委派要求】当前会话已上传 PDF 文件。只要用户任务涉及该 PDF 的阅读、摘要、提取、审查或分析，"
        "必须先调用 task 工具，将任务委派给 pdf-document-specialist；等待子 Agent 返回文件证据和结构化结论后，再由主 Agent 汇总。"
        "不得由主 Agent 直接读取 PDF 后跳过子 Agent。若 PDF 是扫描件或无法提取文本，必须明确报告限制。"
        if has_pdf
        else ""
    )
    return create_deep_agent(
        model=model,
        tools=registry["all"],
        system_prompt=SYSTEM_PROMPT
        + "\n\n"
        + planning_instruction
        + pdf_routing_instruction,
        middleware=[TodoListMiddleware()],
        subagents=subagents,
        backend=backend,
        skills=["/skills/"],
        # 当前会话 AGENTS.md + 跨 conversation 的共享 AGENTS.md。
        memory=["/AGENTS.md", "/memories/AGENTS.md"],
        permissions=_filesystem_permissions(),
        interrupt_on={
            "create_word_document": True,
            "create_excel_workbook": True,
            "create_powerpoint": True,
        },
        checkpointer=get_checkpointer(),
        store=long_term_store,
    )
