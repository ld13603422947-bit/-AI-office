"""FastAPI 路由层。

路由层只做 HTTP 参数校验、权限边界前置检查和任务投递；
真正的 Agent 调用由 runner.run_turn 负责，避免把模型执行塞进 API 函数。
"""
import asyncio
import json
import shutil
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, UploadFile, File, Form, HTTPException, BackgroundTasks
from pydantic import BaseModel, Field
from typing import Literal
from fastapi.responses import StreamingResponse, FileResponse

# ===== [改 2026-12-03] 原因：删除会话需要同时清理会话工作目录并检查 Checkpointer 线程。 =====
from app.config import settings, UPLOAD_DIR, OUTPUT_DIR, WORKSPACE_DIR
from app.services.repository import (
    create_conversation, get_conversation, list_conversations,
    list_messages, get_run, update_run, add_event,
    get_events, register_file, list_files, create_run_if_idle,
    get_approval, list_pending_approvals,
    has_active_run, delete_conversation,
)
from app.agent.runner import run_turn, resume_approved_run
from app.agent.checkpointer import get_checkpointer, get_invoke_lock
# ===== [改动结束] =====

router = APIRouter(prefix="/api")
ALLOWED_EXTENSIONS = {".pdf", ".docx", ".xlsx", ".csv", ".txt", ".md"}


# 教学提示：ApprovalDecision 封装一组相关状态/行为；重点关注它在分层架构中的职责。
class ApprovalDecision(BaseModel):
    """前端审批请求；审批只能是明确批准或拒绝，不能由模型替用户提交。"""
    decision: Literal["approve", "reject"]
    reason: str = Field(default="", max_length=1000)


# 教学提示：返回应用模式和基础状态；health=ok 不代表模型服务已经连通。
@router.get("/health")
def health():
    """返回基础健康状态。该接口不代表模型 API 已连通。"""
    return {
        "status": "ok",
        "mode": settings.agent_mode,
        "continuous_conversation": settings.agent_mode.lower() == "deepagents",
    }


# 教学提示：提供会话列表 HTTP 接口，路由层只负责请求/响应，不直接调用模型。
@router.get("/conversations")
def conversations():
    """列出会话历史，前端左侧会话列表使用。"""
    return list_conversations()


# 教学提示：创建新业务会话并返回固定的 thread_id 映射。
@router.post("/conversations")
def new_conversation():
    """创建一个新的业务会话，同时在数据库中分配稳定 thread_id。"""
    return create_conversation()


# ===== [改 2026-12-03] 原因：新增会话删除接口，必须同时清理业务库、Agent Checkpoint 和会话工作目录。 =====
def _safe_remove_conversation_dirs(conversation_id: str) -> None:
    """只删除当前会话专属目录，拒绝任何 ID 中的路径穿越。"""
    if Path(conversation_id).name != conversation_id:
        return
    for root in (UPLOAD_DIR, OUTPUT_DIR, WORKSPACE_DIR):
        base = root.resolve()
        target = (base / conversation_id).resolve()
        # 只有目标确实位于受控根目录的直接子目录时才允许删除。
        if base in target.parents and target.is_dir():
            shutil.rmtree(target, ignore_errors=True)


@router.delete("/conversations/{cid}")
def delete_conversation_route(cid: str):
    """删除会话；运行中或等待审批的会话不允许删除，避免破坏正在恢复的 Graph。"""
    conversation = get_conversation(cid)
    if not conversation:
        raise HTTPException(status_code=404, detail="会话不存在")
    if has_active_run(cid):
        raise HTTPException(status_code=409, detail="当前会话仍有任务执行或等待审批，请完成后再删除")
    thread_id = conversation.get("thread_id") or f"office:{cid}"
    with get_invoke_lock():
        deleted = delete_conversation(cid)
        # Checkpoint 清理是尽力而为：业务数据已删除后，残留 checkpoint 不会再被本会话访问。
        try:
            get_checkpointer().delete_thread(thread_id)
        except Exception:
            pass
        _safe_remove_conversation_dirs(cid)
    return {"deleted": deleted, "conversation_id": cid}
# ===== [改动结束] =====


# 教学提示：聚合会话元数据、聊天消息和文件登记信息供前端初始化。
@router.get("/conversations/{cid}")
def conversation_detail(cid: str):
    """读取会话详情、消息和已登记上传文件。"""
    item = get_conversation(cid)
    if not item:
        raise HTTPException(status_code=404, detail="会话不存在")
    item["messages"] = list_messages(cid)
    item["files"] = list_files(cid)
    return item


# 教学提示：校验请求、原子创建 run、保存上传文件并把任务投递到后台 Runner。
@router.post("/conversations/{cid}/messages")
async def send_message(
    cid: str,
    background_tasks: BackgroundTasks,
    prompt: str = Form(...),
    files: list[UploadFile] = File(default=[]),
):
    """接收一轮消息与可选文件，然后将任务交给后台 Runner。

    一个会话同一时间只允许一轮 Agent 执行，避免两个请求同时更新同一 thread。
    上传文件以随机存储名保存，原始文件名仅用于展示和 Agent 工具检索。
    """
    if not get_conversation(cid):
        raise HTTPException(status_code=404, detail="会话不存在")
    prompt = prompt.strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="请输入本轮办公需求")

    # 使用单个 SQLite 写事务完成“检查是否空闲 + 创建 run”，避免两个请求同时通过检查。
    try:
        # 在后台执行前先拿到唯一 run_id；数据库层原子检查同一会话是否空闲。
        run_id = create_run_if_idle(cid, prompt)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    upload_folder = (UPLOAD_DIR / cid).resolve()
    upload_folder.mkdir(parents=True, exist_ok=True)
    total_bytes = 0
    max_bytes = settings.max_upload_mb * 1024 * 1024

    # 上传与任务绑定在同一个 run_id 下，便于审计和后续文件检索。
    for upload in files:
        if not upload.filename:
            continue
        # 只使用 basename，避免用户通过 ../ 形式构造目录穿越路径。
        original_name = Path(upload.filename).name
        extension = Path(original_name).suffix.lower()
        if extension not in ALLOWED_EXTENSIONS:
            add_event(cid, run_id, "warning", f"不支持的文件类型，已跳过：{original_name}")
            continue

        # 分块读取，防止一次性把大文件全部放进内存。
        chunks = []
        while True:
            chunk = await upload.read(1024 * 1024)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > max_bytes:
                update_run(run_id, status="failed", error_text="上传文件总大小超限")
                raise HTTPException(
                    status_code=413,
                    detail=f"本轮上传文件总大小超过 {settings.max_upload_mb} MB",
                )
            chunks.append(chunk)

        stored_name = f"{uuid4().hex}_{original_name}"
        target = (upload_folder / stored_name).resolve()
        if upload_folder not in target.parents:
            raise HTTPException(status_code=400, detail="非法文件名")
        content = b"".join(chunks)
        target.write_bytes(content)

        # 登记后 Agent 工具才能通过 resolve_upload 找到文件；同时记录大小供审计。
        register_file(cid, run_id, original_name, stored_name, extension.lstrip("."), "user_upload", len(content))
        add_event(cid, run_id, "upload", f"已接收文件：{original_name}")

    # FastAPI BackgroundTasks 在响应生命周期内执行；复杂生产任务建议替换为 Celery/RQ/队列。
    # HTTP 请求快速返回；耗时 Agent 工作由 Runner 后台执行。
    background_tasks.add_task(run_turn, cid, run_id, prompt)
    return {"run_id": run_id, "conversation_id": cid, "status": "queued"}


# 教学提示：返回待审批记录供前端展示，不会在 GET 请求中执行敏感操作。
@router.get("/conversations/{cid}/approvals")
def pending_approvals(cid: str):
    """返回当前会话待审批动作；只展示，不会执行工具。"""
    if not get_conversation(cid):
        raise HTTPException(status_code=404, detail="会话不存在")
    return list_pending_approvals(cid)


# 教学提示：校验审批归属和状态后，把人工决定交给后台恢复流程。
@router.post("/conversations/{cid}/approvals/{approval_id}")
def decide_approval(
    cid: str, approval_id: str, body: ApprovalDecision, background_tasks: BackgroundTasks
):
    """用户明确批准/拒绝后，恢复同一 LangGraph thread 的中断执行。"""
    approval = get_approval(approval_id)
    if not approval or approval["conversation_id"] != cid:
        raise HTTPException(status_code=404, detail="审批记录不存在")
    if approval["status"] != "pending":
        raise HTTPException(status_code=409, detail="该审批已经处理，不能重复提交")
    run = get_run(approval["run_id"])
    if not run or run["status"] != "waiting_approval":
        raise HTTPException(status_code=409, detail="关联任务当前不在等待审批状态")
    background_tasks.add_task(resume_approved_run, approval_id, body.decision, body.reason)
    return {"approval_id": approval_id, "run_id": approval["run_id"],
            "decision": body.decision, "status": "resuming"}


# 教学提示：提供聊天消息刷新接口。
@router.get("/conversations/{cid}/messages")
def messages(cid: str):
    """供前端刷新消息列表。"""
    if not get_conversation(cid):
        raise HTTPException(status_code=404, detail="会话不存在")
    return list_messages(cid)


# 教学提示：查询单轮 run 的状态和结果。
@router.get("/runs/{rid}")
def run_detail(rid: str):
    """查询单轮任务状态，适合调试和后续任务中心页面。"""
    item = get_run(rid)
    if not item:
        raise HTTPException(status_code=404, detail="任务不存在")
    return item


# 教学提示：使用 SSE 持续推送事件；after_id 是增量游标，心跳用于维持空闲连接。
@router.get("/conversations/{cid}/events")
async def event_stream(cid: str, after_id: int = 0):
    """以 Server-Sent Events 推送增量执行事件。

    after_id 可用于断线后从最后一条事件继续拉取。当前前端首次打开会从 0 开始。
    空闲连接发送 keep-alive，避免代理过早关闭连接。
    """
    if not get_conversation(cid):
        raise HTTPException(status_code=404, detail="会话不存在")

    # SSE 生成器循环读取事件表，按事件 ID 推送新增事件。
    async def stream():
        last_event_id = after_id
        while True:
            # ===== [改 2026-12-03] 原因：会话被删除后旧 SSE 连接应主动结束，避免永久空转。 =====
            if not get_conversation(cid):
                return
            # ===== [改动结束] =====
            batch = get_events(cid, last_event_id)
            for event in batch:
                last_event_id = event["id"]
                payload = json.dumps(event, ensure_ascii=False)
                yield f"id: {last_event_id}\nevent: office_event\ndata: {payload}\n\n"

            # 若没有任务运行且本轮事件已读完，进入低频心跳状态；连接仍保持以接收下一轮事件。
            from app.database import get_conn
            with get_conn() as conn:
                active_count = conn.execute(
                    "SELECT COUNT(*) AS n FROM runs WHERE conversation_id=? AND status IN ('queued','running','waiting_approval')",
                    (cid,),
                ).fetchone()["n"]

            if active_count == 0 and not batch:
                yield "event: idle\ndata: {}\n\n"
                await asyncio.sleep(1.5)
            else:
                yield ": keep-alive\n\n"
                await asyncio.sleep(0.12)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# 教学提示：只展示数据库登记为 agent_output 且磁盘文件存在的成果。
@router.get("/conversations/{cid}/files")
def output_files(cid: str):
    """列出会话的交付文件，不返回磁盘绝对路径。"""
    if not get_conversation(cid):
        raise HTTPException(status_code=404, detail="会话不存在")
    folder = (OUTPUT_DIR / cid).resolve()
    if not folder.exists():
        return []
    # 只展示数据库登记为 agent_output 的成果，避免把临时文件或未知文件暴露给用户。
    results = []
    for record in list_files(cid):
        if record["file_role"] != "agent_output":
            continue
        target = (folder / Path(record["stored_name"]).name).resolve()
        if folder in target.parents and target.is_file():
            results.append({"filename": target.name, "size": target.stat().st_size})
    return results


# 教学提示：下载前同时检查会话目录、数据库登记和文件存在性，拒绝路径穿越。
@router.get("/conversations/{cid}/download/{filename}")
def download(cid: str, filename: str):
    """只允许下载当前会话输出目录中的文件，拒绝路径穿越。"""
    if not get_conversation(cid):
        raise HTTPException(status_code=404, detail="会话不存在")
    base = (OUTPUT_DIR / cid).resolve()
    target = (base / Path(filename).name).resolve()
    # 下载权限不只看文件是否存在，还要检查该文件确实登记为当前会话成果。
    registered = any(
        item["file_role"] == "agent_output" and item["stored_name"] == target.name
        for item in list_files(cid)
    )
    if base not in target.parents or not registered or not target.is_file():
        raise HTTPException(status_code=404, detail="成果文件不存在或未登记")
    return FileResponse(target, filename=target.name)
