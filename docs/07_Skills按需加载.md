# 07｜Skills：可复用的专业工作流程

## 1. Skill 是什么

Skill 是一组可复用的专业工作说明，通常以 `SKILL.md` 作为入口。它告诉 Agent 在某类任务中应该如何工作、遵循哪些规则、读取哪些参考资料以及采用什么输出标准。

Skill 不等于 Tool：
- Tool 执行一个动作，例如分析 CSV、生成 DOCX。
- Skill 指导一类工作流程，例如如何做经营分析、如何写报告、如何设计 PPT。

## 2. 本项目三个 Skills

| Skill | 路径 | 适用任务 |
|---|---|---|
| sales-analysis | `backend/skills/sales-analysis/SKILL.md` | 销售数据口径、指标解释、维度分析 |
| business-report | `backend/skills/business-report/SKILL.md` | 正式报告结构、证据、结论和建议 |
| ppt-design | `backend/skills/ppt-design/SKILL.md` | PPT 故事线、页面结构和视觉表达 |

每个 Skill 都有 frontmatter 中的 `name` 和 `description`。Agent 首先看到 Skill 元数据，再根据任务需要读取正文。不要把整个 Skills 目录的所有正文一次性拼进 System Prompt，否则会浪费上下文并干扰不相关任务。

## 3. Skills 路径为什么是 `/skills/`

`FilesystemBackend` 的 `root_dir` 指向当前 conversation workspace。Deep Agents 的 `skills` 参数使用相对于 Backend root 的 POSIX 虚拟路径，而不是宿主机 Windows 绝对路径。

```python
backend = FilesystemBackend(root_dir=str(workspace), virtual_mode=True)
skills = ["/skills/"]
```

`prepare_workspace()` 将项目内的 Skill 源目录复制到当前会话的 `workspace/skills/`。这样每个会话都有独立的可读目录，且 Agent 不能通过 Skill 路径写入源代码目录。

## 4. Skills Middleware 的工作方式

大致流程：
1. Agent 启动，Skills Middleware 扫描 Skill 目录。
2. 读取 `SKILL.md` frontmatter，建立 Skill 名称和描述元数据。
3. 用户提出具体任务。
4. Agent 根据任务判断是否需要某个 Skill。
5. Agent 调用文件读取工具读取对应 Skill 正文。
6. 按 Skill 的流程完成任务。

不要把“目录扫描成功”当作“Skill 已经被模型使用”。验证需要看实际读取记录和输出是否遵循 Skill 规则。

## 5. 示例：销售分析 Skill

用户提出“分析销售数据，比较区域、产品和渠道表现”时，Agent 应：
- 先识别实际字段，不预设所有列都存在。
- 使用 pandas 工具计算指标，而不是语言模型心算。
- 区分总量、均值、比例和分组统计。
- 报告数据时间范围、缺失值和计算限制。
- 结论必须能回溯到数据字段和计算结果。

## 6. Skill 与工具如何协作

```text
用户要求经营分析
       │
       ▼
Agent 读取 sales-analysis Skill
       │
       ▼
Agent 发现 analyze_spreadsheet 工具
       │
       ▼
pandas 确定性计算 KPI 和分组结果
       │
       ▼
Agent 根据 Skill 解释结果并形成报告内容
```

Skill 不能代替实际计算工具；工具也不包含完整业务方法论。两者组合才能让输出既可执行又有专业规范。

## 7. 常见故障

- 找不到 Skill：检查目录是否复制到当前会话 workspace；检查 frontmatter 格式；确认 `skills=["/skills/"]` 与 Backend root 一致。
- 选错 Skill：检查 description 是否明确描述适用任务；避免不同 Skill 的 description 高度重叠。
- 只读了 Skill 名称没读正文：检查 Agent 执行事件/文件读取记录和 Prompt 指令。
- Windows 绝对路径无效：不要传 `C:\...`；Skills 参数应使用虚拟 POSIX 路径。

## 8. Subagent 的 Skill 范围

主 Agent 的 `skills=["/skills/"]` 可以发现三个 Skill；Subagent 不应默认继承全部 Skill。项目在 Subagent spec 中按角色设置：data-analyst 只加载 sales-analysis，document-specialist 加载 business-report，presentation-specialist 加载 ppt-design，meeting-review-specialist 加载 business-report。research-specialist 当前没有专属 Skill。这样可以避免子 Agent 加载无关专业说明。
