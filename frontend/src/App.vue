<script setup lang="ts">
// ===== [改 2026-12-03] 原因：新增 computed 过滤执行事件；新增 ElMessageBox 做删除确认。 =====
import {ref,computed,onMounted,onBeforeUnmount,nextTick} from 'vue'
import {ElMessage,ElMessageBox} from 'element-plus'
import {getHealth,getConversations,createConversation,deleteConversation,getMessages,getOutputs,sendMessage,downloadUrl,getPendingApprovals,decideApproval,type Conversation,type ChatMessage,type OfficeEvent,type OutputFile,type Approval} from './api'
// ===== [改动结束] =====
// Vue 响应式状态：会话、消息、事件、成果和审批变化后自动刷新页面。
const conversations=ref<Conversation[]>([]),active=ref<Conversation|null>(null),messages=ref<ChatMessage[]>([]),events=ref<OfficeEvent[]>([]),outputs=ref<OutputFile[]>([]),pendingApprovals=ref<Approval[]>([])
const prompt=ref(''),files=ref<File[]>([]),busy=ref(false),streamingText=ref(''),uploadInput=ref<HTMLInputElement|null>(null),mode=ref<'demo'|'deepagents'>('demo')
// ===== [改 2026-12-03] 原因：token 增量事件数量巨大，默认不塞进执行过程列表；保留开关供排查。 =====
const showDeltas=ref(false)
const visibleEvents=computed(()=>showDeltas.value?events.value:events.value.filter(e=>e.event_type!=='assistant_delta'))
// ===== [改动结束] =====
let source:EventSource|null=null
async function refresh(){conversations.value=await getConversations()}
function closeStream(){source?.close();source=null}
// 打开会话时先关闭旧 SSE，再加载历史数据并建立当前会话事件流。
async function openConversation(c:Conversation){
 closeStream();active.value=c;streamingText.value='';messages.value=await getMessages(c.id);outputs.value=await getOutputs(c.id);pendingApprovals.value=await getPendingApprovals(c.id);events.value=[]
 source=new EventSource(`/api/conversations/${c.id}/events`)
 source.addEventListener('office_event',async(e:MessageEvent)=>{
  const item=JSON.parse(e.data) as OfficeEvent
  if(!events.value.some(x=>x.id===item.id))events.value.push(item)
  // token 增量只更新当前临时气泡，不反复请求完整聊天记录，避免流式输出闪烁。
  if(item.event_type==='assistant_stream_start'){streamingText.value='';return}
  if(item.event_type==='assistant_delta'){streamingText.value+=item.message;return}
  if(['completed','error','approval_required'].includes(item.event_type)){
   messages.value=await getMessages(c.id);outputs.value=await getOutputs(c.id);pendingApprovals.value=await getPendingApprovals(c.id)
   streamingText.value=''
  }else{
   outputs.value=await getOutputs(c.id);pendingApprovals.value=await getPendingApprovals(c.id)
  }
  await refresh()
 })
}
async function fresh(){closeStream();const conversation=await createConversation();await refresh();await openConversation(conversation)}
// ===== [改 2026-12-03] 原因：侧边栏删除按钮调用；删除前二次确认，删除当前会话后自动切换或新建。 =====
async function removeConversation(c:Conversation){
 try{await ElMessageBox.confirm(`确定删除会话「${c.title}」吗？消息、执行记录、成果文件和 Agent 状态都会被删除，且无法恢复。`,'删除会话',{type:'warning',confirmButtonText:'删除',cancelButtonText:'取消'})}catch{return}
 try{
  if(active.value?.id===c.id)closeStream()
  await deleteConversation(c.id)
  ElMessage.success('会话已删除')
  await refresh()
  if(active.value?.id===c.id){
   active.value=null
   if(conversations.value.length)await openConversation(conversations.value[0])
   else await fresh()
  }
 }catch(e:any){ElMessage.error(e?.response?.data?.detail||'删除会话失败')}
}
// ===== [改动结束] =====
// 审批按钮由真实用户点击触发；前端只提交决定，后端负责恢复 Graph。
async function approvalAction(a:Approval,decision:'approve'|'reject'){if(!active.value)return;try{await decideApproval(active.value.id,a.id,decision,decision==='reject'?'用户拒绝本次文件生成操作':'');ElMessage.success(decision==='approve'?'已批准，Agent 将继续执行':'已拒绝，Agent 将调整任务');pendingApprovals.value=await getPendingApprovals(active.value.id)}catch(e:any){ElMessage.error(e?.response?.data?.detail||'审批提交失败')}}
function onFiles(e:Event){const el=e.target as HTMLInputElement;if(el.files)files.value.push(...Array.from(el.files));el.value=''}
// 发送任务时阻止重复点击，提交消息和文件后刷新当前会话数据。
async function send(){if(!active.value||!prompt.value.trim()||busy.value)return;busy.value=true;const p=prompt.value.trim();try{await sendMessage(active.value.id,p,files.value);prompt.value='';files.value=[];await refresh();messages.value=await getMessages(active.value.id);ElMessage.success('本轮任务已提交')}catch(e:any){ElMessage.error(e?.response?.data?.detail||'提交失败')}finally{busy.value=false}}
function time(s:string){return new Date(s).toLocaleString('zh-CN',{hour12:false})}
// 页面启动：读取运行模式、会话列表，优先恢复最近一次会话。
onMounted(async()=>{try{const health=await getHealth();mode.value=health.mode}catch{}await refresh();if(conversations.value.length)await openConversation(conversations.value[0]);else await fresh()})
// 组件卸载时关闭 SSE，避免页面离开后仍保持无用连接。
onBeforeUnmount(closeStream)
</script>
<template>
<div class="app-shell">
 <aside class="sidebar"><div class="brand"><span class="brand-mark">AI</span><div><b>智办公 Agent</b><small>DEEP AGENTS 2.2</small></div></div><button class="new-chat" @click="fresh">＋ 新建会话</button><div class="side-label">历史会话</div>
 <!-- ===== [改 2026-12-03] 原因：历史会话增加删除按钮，点击删除不会误触发打开会话。 ===== -->
 <div v-for="c in conversations" :key="c.id" class="conversation-row" :class="{selected:active?.id===c.id}"><button class="conversation" @click="openConversation(c)">{{c.title}}</button><button class="conversation-delete" title="删除会话" @click.stop="removeConversation(c)">×</button></div>
 <!-- ===== [改动结束] ===== -->
 <div class="side-tip">同一会话内连续交流，Agent 会恢复历史上下文与工作区。</div></aside>
 <main class="main" v-if="active"><header><div><b>AI Office Agent</b><span>复杂办公任务规划、专业协作与文件交付</span></div><span class="mode">{{mode==='deepagents'?'Deep Agents 实时模式':'Demo 模式（不调用模型）'}}</span></header>
 <div class="content"><section class="chat"><div class="chat-title"><h1>{{active.title}}</h1><p>可以连续追问、修改上一轮成果，或基于已有文件继续工作。</p></div>
 <div class="messages"><div v-if="!messages.length" class="empty"><div class="spark">✦</div><h2>今天有什么办公任务？</h2><p>例如：分析销售数据、生成报告，再把报告整理成 PPT。</p></div>
 <article v-for="m in messages" :key="m.id" class="message" :class="m.role"><div class="avatar">{{m.role==='user'?'我':'AI'}}</div><div class="bubble"><div class="role-label">{{m.role==='user'?'你':'智办公 Agent'}}</div><pre>{{m.content}}</pre><small>{{time(m.created_at)}}</small></div></article><article v-if="streamingText" class="message assistant streaming"><div class="avatar">AI</div><div class="bubble"><div class="role-label">智办公 Agent · 正在生成</div><pre>{{streamingText}}▍</pre></div></article></div>
 <div class="composer"><textarea v-model="prompt" placeholder="继续描述你的办公需求……（Ctrl + Enter 发送）" @keydown.ctrl.enter="send"/><div class="composer-foot"><button class="attach" @click="uploadInput?.click()">＋ 上传文件</button><input ref="uploadInput" type="file" hidden multiple accept=".pdf,.docx,.xlsx,.csv,.txt,.md" @change="onFiles"/><span>{{files.length ? `已选择 ${files.length} 个附件（不会显示在聊天记录中）` : '支持 PDF / DOCX / XLSX / CSV / TXT / MD'}}</span><button v-if="files.length" class="attach" @click="files=[]">清空附件</button><button class="send" :disabled="busy||!prompt.trim()" @click="send">{{busy?'提交中…':'发送任务 ↑'}}</button></div></div></section>
 <aside class="activity"><!-- ===== [改 2026-12-03] 原因：旧版只显示最后 40 条且倒序，token 增量会把真正的规划/工具步骤挤没。 ===== -->
<section class="panel"><h3>执行过程 <small>{{visibleEvents.length}} 条事件</small></h3><label class="event-toggle"><input type="checkbox" v-model="showDeltas"/> 显示 token 增量</label>
<!-- ===== [改 2026-12-03] 原因：把事件列表包成独立滚动容器，鼠标滚轮只滚动这一块，不影响中间聊天区。 ===== -->
<div class="event-list"><div v-if="!visibleEvents.length" class="muted">提交任务后显示 Agent 规划、节点和工具执行记录。</div><div v-for="ev in visibleEvents" :key="ev.id" class="event"><i></i><div><b>{{ev.message}}</b><small>{{ev.event_type}} · {{time(ev.created_at)}}</small></div></div></div>
<!-- ===== [改动结束] ===== --></section>
<!-- ===== [改动结束] ===== --><section class="panel approval-panel" v-if="pendingApprovals.length"><h3>待人工审批 <small>{{pendingApprovals.length}} 项</small></h3><div v-for="a in pendingApprovals" :key="a.id" class="approval-item"><b>Agent 请求执行受审批保护的操作</b><pre>{{JSON.stringify(a.payload,null,2)}}</pre><div class="approval-actions"><button @click="approvalAction(a,'reject')">拒绝</button><button @click="approvalAction(a,'approve')">批准执行</button></div></div></section><section class="panel"><h3>交付成果 <small>{{outputs.length}} 个文件</small></h3><div v-if="!outputs.length" class="muted">生成的 Word、Excel、PPT 将显示在这里。</div><a v-for="f in outputs" :key="f.filename" class="file-link" :href="downloadUrl(active.id,f.filename)"><span>📄 {{f.filename}}</span><small>{{(f.size/1024).toFixed(1)}} KB ↓</small></a></section><section class="panel principle"><h3>连续对话机制</h3><p>conversation_id → LangGraph thread_id</p><p>审批通过后使用 Command(resume=...) 恢复同一执行线程。</p><p>SQLite Checkpointer 恢复 Agent 状态；独立工作区保存中间文件；StoreBackend 保存跨会话长期记忆；业务消息表负责前端展示。</p></section></aside></div></main>
</div>
</template>
