<script setup lang="ts">
import { ref, onMounted, nextTick, computed, watch } from 'vue'
import axios from 'axios'
import { marked } from 'marked'

// Types
interface Message {
  role: 'user' | 'ai' | 'system'
  content: string
  logs?: LogItem[]
  files?: FileItem[]
  timestamp?: number
}

interface LogItem {
  type: string
  title: string
  details: any
  timestamp: string
}

interface FileItem {
  name: string
  path: string
  url: string
}

interface Conversation {
  thread_id: string
  title: string
  created_at: string
  updated_at: string
  message_count: number
}

// =====================================================================
// localStorage 持久化：保存/恢复当前 thread_id
// =====================================================================
const LS_THREAD_KEY = 'deepsearch_current_thread_id'
const API_BASE = 'http://localhost:8000'

function saveThreadIdToLocalStorage(threadId: string) {
  localStorage.setItem(LS_THREAD_KEY, threadId)
}

function loadThreadIdFromLocalStorage(): string | null {
  return localStorage.getItem(LS_THREAD_KEY)
}

// State
const inputQuery = ref('')
const messages = ref<Message[]>([])
const status = ref<'idle' | 'running'>('idle')
const socket = ref<WebSocket | null>(null)
const currentSessionPath = ref('')
const currentSessionUrl = ref('')
const messagesEndRef = ref<HTMLElement | null>(null)
const isWelcomeScreen = computed(() => messages.value.length === 0)
const isFileSidebarOpen = ref(false)
const fileList = ref<any[]>([])

// 会话列表 & 左侧栏状态
const conversations = ref<Conversation[]>([])
const isLoadingConversations = ref(false)

// 尝试从 localStorage 恢复上次的会话 ID，否则生成新的
const currentThreadId = ref(loadThreadIdFromLocalStorage() || crypto.randomUUID())

// 监听 threadId 变化自动保存到 localStorage
watch(currentThreadId, (newId) => {
  saveThreadIdToLocalStorage(newId)
})

// Helper: Scroll to bottom
const scrollToBottom = async () => {
  await nextTick()
  if (messagesEndRef.value) {
    messagesEndRef.value.scrollIntoView({ behavior: 'smooth' })
  }
}

// Fetch Files
const fetchFiles = async () => {
  if (!currentSessionPath.value) return
  try {
    const res = await axios.get(`${API_BASE}/api/files`, {
      params: { path: currentSessionPath.value }
    })
    if (res.data.files) {
      fileList.value = res.data.files.map((f: any) => ({
        ...f,
        url: `${API_BASE}/api/download?path=${encodeURIComponent(f.path)}`
      }))
    }
  } catch (e) {
    console.error('Failed to fetch files', e)
  }
}

// WebSocket Connection
const connectWebSocket = () => {
  const wsUrl = `ws://localhost:8000/ws/${currentThreadId.value}`
  const ws = new WebSocket(wsUrl)

  ws.onopen = () => {
    console.log('WebSocket Connected')
  }

  ws.onmessage = (event) => {
    try {
      const data = JSON.parse(event.data)
      handleSocketMessage(data)
    } catch (e) {
      console.error('Error parsing WS message:', e)
    }
  }

  ws.onclose = () => {
    console.log('WebSocket Disconnected, retrying in 3s...')
    setTimeout(connectWebSocket, 3000)
  }

  socket.value = ws
}

// Handle Incoming Messages
const handleSocketMessage = (data: any) => {
  const { type, event, message, data: eventData } = data

  if (type === 'pong') return

  let lastAiMsg = messages.value.slice().reverse().find(m => m.role === 'ai')
  
  if (event === 'session_created') {
    currentSessionPath.value = eventData.path
    const parts = eventData.path.split(/output[\\/]/)
    if (parts.length > 1) {
      currentSessionUrl.value = `${API_BASE}/outputs/${parts[1].replace(/\\/g, '/')}`
    }
    isFileSidebarOpen.value = true
    fetchFiles()
  } else if (event === 'tool_start') {
    // 触发文件列表刷新，以确保用户能看到生成的文件
    if (currentSessionPath.value) {
      // 延迟一点刷新，因为工具刚开始运行，文件可能还没生成
      // 但如果是“写入文件”类工具，可能很快就有了
      // 这里可以尝试立即刷新 + 延迟刷新
      fetchFiles()
      setTimeout(fetchFiles, 2000)
    }

    if (lastAiMsg) {
      if (!lastAiMsg.logs) lastAiMsg.logs = []
      lastAiMsg.logs.push({
        type: 'tool',
        title: `使用的工具： ${eventData.tool_name}...`,
        details: eventData.args,
        timestamp: new Date().toLocaleTimeString()
      })
      
      if (eventData.args && eventData.args.filename && currentSessionUrl.value) {
        if (!lastAiMsg.files) lastAiMsg.files = []
        const fileUrl = `${currentSessionUrl.value}/${eventData.args.filename}`
        // Avoid duplicates
        if (!lastAiMsg.files.find(f => f.name === eventData.args.filename)) {
           lastAiMsg.files.push({
            name: eventData.args.filename,
            path: eventData.args.filename,
            url: fileUrl
          })
        }
      }
    }
  } else if (event === 'assistant_call') {
    // 同样刷新文件列表
    if (currentSessionPath.value) {
        fetchFiles()
    }
     if (lastAiMsg) {
      if (!lastAiMsg.logs) lastAiMsg.logs = []
      lastAiMsg.logs.push({
        type: 'agent',
        title: `正在使用助手： ${eventData.assistant_name}...`,
        details: eventData.args,
        timestamp: new Date().toLocaleTimeString()
      })
    }
  } else if (event === 'task_result') {
    if (lastAiMsg) {
      lastAiMsg.content = eventData.result
    } else {
       messages.value.push({
        role: 'ai',
        content: eventData.result,
        timestamp: Date.now()
      })
    }
    status.value = 'idle'
    fetchFiles()
  } else if (event === 'error') {
     messages.value.push({
      role: 'system',
      content: `Error: ${message}`,
      timestamp: Date.now()
    })
    status.value = 'idle'
  }
  
  scrollToBottom()
}

// Send Message
const sendMessage = async () => {
  if ((!inputQuery.value.trim() && selectedFiles.value.length === 0) || status.value === 'running') return

  const query = inputQuery.value
  inputQuery.value = ''
  status.value = 'running'

  messages.value.push({
    role: 'user',
    content: query,
    timestamp: Date.now()
  })

  messages.value.push({
    role: 'ai',
    content: '', // Start empty, show "Thinking" via logs/status if needed, or placeholder
    logs: [],
    files: [],
    timestamp: Date.now()
  })

  scrollToBottom()

  // Handle File Upload
  if (selectedFiles.value.length > 0) {
    console.log('Uploading files:', selectedFiles.value)
    
    // Log to UI
    const lastAiMsg = messages.value[messages.value.length - 1]
    if (lastAiMsg && lastAiMsg.role === 'ai') {
        if (!lastAiMsg.logs) lastAiMsg.logs = []
        
        const fileDetails = selectedFiles.value.map(f => ({ name: f.name, size: f.size }))
        
        lastAiMsg.logs.push({
            type: 'info',
            title: `Uploading ${selectedFiles.value.length} file(s)...`,
            details: fileDetails,
            timestamp: new Date().toLocaleTimeString()
        })
    }

    // Actual Upload
    try {
        const formData = new FormData()
        // Ensure thread_id is available
        if (typeof currentThreadId !== 'undefined' && currentThreadId.value) {
             formData.append('thread_id', currentThreadId.value)
        } else {
             // Fallback if no thread ID (should ideally not happen as initialized in state)
             console.warn('No thread ID found for upload')
        }

        selectedFiles.value.forEach(file => {
            console.log(`Appending file to FormData: name=${file.name}, size=${file.size}, type=${file.type}`)
            formData.append('files', file)
        })

        await axios.post(`${API_BASE}/api/upload`, formData, {
            headers: {
                'Content-Type': 'multipart/form-data'
            }
        })
        
        // Clear files after successful upload
        selectedFiles.value = []
        
        if (lastAiMsg && lastAiMsg.logs) {
            lastAiMsg.logs.push({
                type: 'success',
                title: 'Files uploaded successfully',
                details: null,
                timestamp: new Date().toLocaleTimeString()
            })
        }

    } catch (e: any) {
        console.error('Upload failed', e)
        if (lastAiMsg && lastAiMsg.logs) {
            lastAiMsg.logs.push({
                type: 'error',
                title: 'File upload failed',
                details: e.message || 'Unknown error',
                timestamp: new Date().toLocaleTimeString()
            })
        }
        // Don't stop task execution, but maybe warn user?
    }
  }

  try {
    const payload: any = { query }
    // Only add thread_id if it exists and is not empty
    if (typeof currentThreadId !== 'undefined' && currentThreadId.value) {
      payload.thread_id = currentThreadId.value
    }
    console.log('Sending request payload:', payload)
    const res = await axios.post(`${API_BASE}/api/task`, payload)

    if (res.data && res.data.thread_id) {
      currentThreadId.value = res.data.thread_id
    }
    // 刷新对话列表（新对话会出现在侧边栏）
    loadConversations()
  } catch (error: any) {
    console.error('Request failed:', error)
    let errorMsg = 'Failed to send request.'
    if (error.message) errorMsg += ` (${error.message})`
    if (error.response && error.response.data) {
        errorMsg += ` Server says: ${JSON.stringify(error.response.data)}`
    }
    
    messages.value.push({
      role: 'system',
      content: errorMsg,
      timestamp: Date.now()
    })
    status.value = 'idle'
  }
}

// File Upload
const fileInputRef = ref<HTMLInputElement | null>(null)
const selectedFiles = ref<File[]>([])

const triggerFileUpload = () => {
  fileInputRef.value?.click()
}

const handleFileChange = (event: Event) => {
  const target = event.target as HTMLInputElement
  if (target.files && target.files.length > 0) {
    // Append new files to existing list
    selectedFiles.value = [...selectedFiles.value, ...Array.from(target.files)]
    console.log('Files selected:', selectedFiles.value)
    // Reset input so same file can be selected again if needed
    target.value = ''
  }
}

const removeFile = (index: number) => {
  selectedFiles.value.splice(index, 1)
}

// Helper: 为从后端加载的消息补充文件下载 URL
function populateFileUrls(messages: Message[], sessionUrl: string) {
  if (!sessionUrl) return
  for (const msg of messages) {
    if (msg.files) {
      for (const file of msg.files) {
        if (!file.url) {
          file.url = `${sessionUrl}/${encodeURIComponent(file.name)}`
        }
      }
    }
  }
}

const renderMarkdown = (text: string) => {
  if (!text) return '<span class="typing-indicator">Thinking...</span>'
  return marked(text)
}

// =====================================================================
// 会话管理函数 (Conversation Management)
// =====================================================================

async function loadConversations() {
  isLoadingConversations.value = true
  try {
    const res = await axios.get(`${API_BASE}/api/conversations`)
    conversations.value = res.data.conversations || []
  } catch (e) {
    console.error('Failed to load conversations', e)
  } finally {
    isLoadingConversations.value = false
  }
}

async function switchConversation(threadId: string) {
  if (currentThreadId.value === threadId) return

  // 关闭现有 WebSocket
  if (socket.value) {
    socket.value.close()
  }

  // 切换 thread ID
  currentThreadId.value = threadId

  // 从后端加载消息历史
  try {
    const res = await axios.get(`${API_BASE}/api/conversations/${threadId}`)
    const msgs = res.data.messages || []
    messages.value = msgs.map((m: any) => ({
      role: m.role,
      content: m.content,
      logs: m.logs,
      files: m.files,
      timestamp: m.timestamp
    }))
    // 恢复 session 路径
    if (res.data.conversation?.session_dir) {
      currentSessionPath.value = res.data.conversation.session_dir
      const parts = res.data.conversation.session_dir.split(/output[\\/]/)
      if (parts.length > 1) {
        currentSessionUrl.value = `${API_BASE}/outputs/${parts[1].replace(/\\/g, '/')}`
      }
      isFileSidebarOpen.value = msgs.length > 0
      populateFileUrls(messages.value, currentSessionUrl.value)
    }
    status.value = 'idle'
  } catch (e) {
    console.error('Failed to load conversation messages', e)
    messages.value = []
  }

  // 重新连接 WebSocket
  connectWebSocket()

  // 刷新文件列表
  if (currentSessionPath.value) {
    fetchFiles()
  }
}

function newConversation() {
  // 关闭现有 WebSocket
  if (socket.value) {
    socket.value.close()
  }

  // 生成新 session ID
  const newId = crypto.randomUUID()
  currentThreadId.value = newId

  // 清空 UI 状态
  messages.value = []
  currentSessionPath.value = ''
  currentSessionUrl.value = ''
  fileList.value = []
  isFileSidebarOpen.value = false
  status.value = 'idle'

  // 重新连接 WebSocket
  connectWebSocket()
}

async function deleteConversation(threadId: string) {
  try {
    await axios.delete(`${API_BASE}/api/conversations/${threadId}`)
    conversations.value = conversations.value.filter(c => c.thread_id !== threadId)

    // 如果删除了当前会话，切换到新会话
    if (currentThreadId.value === threadId) {
      newConversation()
    }
  } catch (e) {
    console.error('Failed to delete conversation', e)
  }
}

function formatDate(isoStr: string): string {
  const date = new Date(isoStr)
  const now = new Date()
  const diffMs = now.getTime() - date.getTime()
  const diffDays = Math.floor(diffMs / (1000 * 60 * 60 * 24))

  if (diffDays === 0) return '今天'
  if (diffDays === 1) return '昨天'
  if (diffDays < 7) return `${diffDays} 天前`
  return date.toLocaleDateString('zh-CN')
}

// =====================================================================
// 生命周期 hooks
// =====================================================================

onMounted(async () => {
  // 1. 加载对话列表
  await loadConversations()

  // 2. 尝试恢复上次的会话
  const savedId = currentThreadId.value
  if (savedId) {
    try {
      const res = await axios.get(`${API_BASE}/api/conversations/${savedId}`)
      if (res.data.messages && res.data.messages.length > 0) {
        messages.value = res.data.messages.map((m: any) => ({
          role: m.role,
          content: m.content,
          logs: m.logs,
          files: m.files,
          timestamp: m.timestamp
        }))
        if (res.data.conversation?.session_dir) {
          currentSessionPath.value = res.data.conversation.session_dir
          const parts = res.data.conversation.session_dir.split(/output[\\/]/)
          if (parts && parts.length > 1) {
            currentSessionUrl.value = `${API_BASE}/outputs/${parts[1].replace(/\\/g, '/')}`
          }
          isFileSidebarOpen.value = true
          populateFileUrls(messages.value, currentSessionUrl.value)
        }
      }
    } catch (e) {
      // 后端无此会话记录（可能被删除或服务重启），重新开始
      console.log('No saved conversation found, starting fresh')
      currentThreadId.value = crypto.randomUUID()
    }
  }

  // 3. 连接 WebSocket
  connectWebSocket()
})
</script>

<template>
  <div class="app-container">
    <!-- Left Sidebar: Conversation List -->
    <aside class="conversation-sidebar">
      <div class="conv-sidebar-top">
        <button class="new-conv-btn" @click="newConversation" title="开始新的研究">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
            <path d="M12 5V19M5 12H19" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
          <span>开启新对话</span>
        </button>
      </div>
      <div class="conv-list">
        <div v-if="conversations.length === 0 && !isLoadingConversations" class="empty-convs">
          暂无对话记录
        </div>
        <div v-if="isLoadingConversations" class="empty-convs">
          加载中...
        </div>
        <div
          v-for="conv in conversations"
          :key="conv.thread_id"
          class="conv-item"
          :class="{ active: conv.thread_id === currentThreadId }"
          @click="switchConversation(conv.thread_id)"
        >
          <div class="conv-item-main">
            <div class="conv-title">{{ conv.title }}</div>
            <div class="conv-meta">
              <span class="conv-date">{{ formatDate(conv.updated_at) }}</span>
              <span class="conv-count">{{ conv.message_count }} 条消息</span>
            </div>
          </div>
          <button
            class="conv-delete-btn"
            @click.stop="deleteConversation(conv.thread_id)"
            title="删除对话"
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
              <path d="M6 19c0 1.1.9 2 2 2h8c1.1 0 2-.9 2-2V7H6v12zM19 4h-3.5l-1-1h-5l-1 1H5v2h14V4z" fill="currentColor"/>
            </svg>
          </button>
        </div>
      </div>
    </aside>

    <!-- Main Content -->
    <main class="main-content" :class="{ 'centered-layout': isWelcomeScreen }">
      
      <!-- Sidebar Toggle Button -->
      <button
        v-if="currentSessionPath && !isFileSidebarOpen"
        class="sidebar-toggle-btn"
        @click="isFileSidebarOpen = true"
        title="打开文件面板"
      >
        <svg width="24" height="24" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
          <path d="M4 6H20M4 12H20M4 18H20" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
      </button>

      <!-- Welcome Screen -->
      <div v-if="isWelcomeScreen" class="welcome-screen">
        <div class="welcome-text">
          <h1>Deep Search Pro</h1>
          <h2>Hi! 有什么我能帮你的吗？</h2>
        </div>
      </div>

      <!-- Chat Area -->
      <div v-else class="chat-scroll-area">
        <div class="chat-container">
          <div v-for="(msg, index) in messages" :key="index" class="message-wrapper" :class="msg.role">
            
            <!-- User Message -->
            <div v-if="msg.role === 'user'" class="message-user">
              <div class="msg-content">{{ msg.content }}</div>
            </div>

            <!-- AI Message -->
            <div v-else-if="msg.role === 'ai'" class="message-ai">
              <div class="ai-avatar">
                <svg width="24" height="24" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
                  <path d="M12 2L14.5 9.5L22 12L14.5 14.5L12 22L9.5 14.5L2 12L9.5 9.5L12 2Z" fill="url(#ds-grad)"/>
                  <defs>
                    <linearGradient id="ds-grad" x1="2" y1="2" x2="22" y2="22" gradientUnits="userSpaceOnUse">
                      <stop stop-color="#D4A35B"/>
                      <stop offset="1" stop-color="#7EC8C9"/>
                    </linearGradient>
                  </defs>
                </svg>
              </div>
              
              <div class="ai-content-wrapper">
                <!-- Logs / Thinking Process -->
                <div v-if="msg.logs && msg.logs.length > 0" class="process-section">
                  <details>
                    <summary>
                      <span class="spinner" v-if="status === 'running' && index === messages.length - 1"></span>
                      查看搜索轨迹
                    </summary>
                    <div class="process-steps">
                      <div v-for="(log, idx) in msg.logs" :key="idx" class="step-item">
                        <div class="step-header">
                          <span class="step-icon">🔧</span>
                          <span class="step-title">{{ log.title }}</span>
                        </div>
                        <div class="step-details" v-if="log.details">
                           <pre>{{ JSON.stringify(log.details, null, 2) }}</pre>
                        </div>
                      </div>
                    </div>
                  </details>
                </div>

                <!-- Text Content -->
                <div class="markdown-body" v-html="renderMarkdown(msg.content)"></div>

                <!-- Files -->
                <div v-if="msg.files && msg.files.length > 0" class="files-grid">
                  <a v-for="file in msg.files" :key="file.name" :href="file.url" target="_blank" class="file-card" :download="file.name">
                    <div class="file-icon">📄</div>
                    <div class="file-info">
                      <div class="file-name">{{ file.name }}</div>
                      <div class="file-type">文件</div>
                    </div>
                  </a>
                </div>
              </div>
            </div>

            <!-- System Message -->
             <div v-else class="message-system">
              {{ msg.content }}
            </div>

          </div>
          <div ref="messagesEndRef" class="spacer-bottom"></div>
        </div>
      </div>

      <!-- Input Area -->
      <footer class="input-footer">
        <!-- File Preview Tab -->
        <div v-if="selectedFiles.length > 0" class="file-preview-container">
          <div v-for="(file, index) in selectedFiles" :key="index" class="file-preview-chip">
            <span class="file-preview-icon">📎</span>
            <span class="file-preview-name">{{ file.name }}</span>
            <button class="file-remove-btn" @click="removeFile(index)" title="Remove file">×</button>
          </div>
        </div>

        <div class="input-container">
          <input 
            type="file" 
            ref="fileInputRef" 
            multiple
            style="display: none" 
            @change="handleFileChange" 
          />
          <button class="upload-btn" @click="triggerFileUpload" :disabled="status === 'running'" title="Upload file">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
              <path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
            </svg>
          </button>
          <textarea 
            v-model="inputQuery" 
            @keydown.enter.exact.prevent="sendMessage"
            placeholder="给 Deep Search Pro 发送消息"
            :disabled="status === 'running'"
          ></textarea>
          <button class="send-btn" @click="sendMessage" :disabled="!inputQuery.trim() && status !== 'running'">
            <svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor">
              <path d="M2.01 21L23 12 2.01 3 2 10l15 2-15 2z"></path>
            </svg>
          </button>
        </div>
        <div class="footer-text">
          AI 研究结果可能存在偏差，请自行核实关键信息。
        </div>
      </footer>
    </main>

    <!-- Right Sidebar (File Explorer) -->
    <aside v-if="isFileSidebarOpen" class="file-sidebar">
      <div class="sidebar-header">
        <h3>文件列表</h3>
        <div style="display: flex; gap: 8px; align-items: center;">
            <button class="folder-btn" @click="fetchFiles" title="刷新文件列表" style="padding: 4px 8px;">
                ↻
            </button>
            <button class="close-btn" @click="isFileSidebarOpen = false">×</button>
        </div>
      </div>
      <div class="file-list">
        <div v-if="fileList.length === 0" class="empty-files">
          暂无文件
        </div>
        <div v-else v-for="file in fileList" :key="file.path" class="file-item">
          <a :href="file.url" target="_blank" class="file-link" :download="file.name">
            <span class="file-icon">📄</span>
            <span class="file-name-text">{{ file.name }}</span>
          </a>
        </div>
      </div>
    </aside>
  </div>
</template>

<style>
/* =====================================================================
   Deep Search Pro — Design System
   Metaphor: Research Instrument (oscilloscope / darkroom safelight)
   Palette: Deep indigo-slate + warm amber accent + teal precision
   Type: Space Grotesk (display) + Inter (body) + JetBrains Mono (code)
   ===================================================================== */

:root {
  /* Background layers — depth through darkness */
  --bg-deep:        #0B0E14;
  --surface-base:   #141820;
  --surface-raised: #1A1F2B;
  --surface-hover:  #202738;

  /* Borders */
  --border-subtle:  #262D3A;
  --border-active:  #3A4355;

  /* Text */
  --text-primary:   #E8EDF4;
  --text-secondary: #8D95A5;
  --text-muted:     #5A6272;

  /* Accents — used sparingly */
  --accent-amber:     #D4A35B;
  --accent-amber-dim: #B08742;
  --accent-teal:      #7EC8C9;
  --accent-teal-dim:  #5FA3A4;

  /* Semantic */
  --status-error:   #E0556A;
  --status-success: #7EC88B;
  --user-msg-bg:    #1D2435;
}

/* =====================================================================
   Base & Layout
   ===================================================================== */

body {
  margin: 0;
  background-color: var(--bg-deep);
  color: var(--text-primary);
  font-family: 'Inter', system-ui, -apple-system, sans-serif;
  overflow: hidden;
}

.app-container {
  display: flex;
  height: 100vh;
  width: 100vw;
}

/* =====================================================================
   Left Sidebar — Research Notebook Index
   ===================================================================== */

.conversation-sidebar {
  width: 260px;
  min-width: 260px;
  background-color: var(--surface-base);
  border-right: 1px solid var(--border-subtle);
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
}

.conv-sidebar-top {
  padding: 1rem 0.75rem;
  border-bottom: 1px solid var(--border-subtle);
}

.new-conv-btn {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 0.5rem;
  padding: 0.6rem 1rem;
  background: transparent;
  border: 1px solid var(--border-active);
  border-radius: 8px;
  color: var(--accent-amber);
  cursor: pointer;
  font-size: 0.875rem;
  font-family: inherit;
  font-weight: 500;
  transition: all 0.2s ease;
  letter-spacing: 0.01em;
}

.new-conv-btn:hover {
  background: rgba(212, 163, 91, 0.08);
  border-color: var(--accent-amber-dim);
}

.new-conv-btn:active {
  transform: scale(0.98);
}

.conv-list {
  flex: 1;
  overflow-y: auto;
  padding: 0.5rem;
}

.empty-convs {
  color: var(--text-muted);
  text-align: center;
  font-size: 0.8rem;
  padding: 2rem 1rem;
}

.conv-item {
  display: flex;
  align-items: center;
  padding: 0.7rem 0.75rem;
  border-radius: 8px;
  cursor: pointer;
  transition: background 0.15s ease;
  margin-bottom: 2px;
  border: 1px solid transparent;
}

.conv-item:hover {
  background: var(--surface-raised);
}

.conv-item.active {
  background: var(--surface-raised);
  border-color: var(--border-active);
}

.conv-item-main {
  flex: 1;
  min-width: 0;
  overflow: hidden;
}

.conv-title {
  font-size: 0.85rem;
  font-weight: 500;
  color: var(--text-primary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  margin-bottom: 0.2rem;
}

.conv-meta {
  display: flex;
  gap: 0.75rem;
  font-size: 0.7rem;
  color: var(--text-muted);
}

.conv-date { flex-shrink: 0; }
.conv-count { flex-shrink: 0; }

.conv-delete-btn {
  flex-shrink: 0;
  background: none;
  border: none;
  color: var(--text-muted);
  cursor: pointer;
  padding: 4px;
  border-radius: 4px;
  opacity: 0;
  transition: opacity 0.15s, color 0.15s;
  display: flex;
  align-items: center;
  justify-content: center;
}

.conv-item:hover .conv-delete-btn { opacity: 1; }

.conv-delete-btn:hover {
  color: var(--status-error);
  background: rgba(224, 85, 106, 0.1);
}

/* =====================================================================
   Main Content Area
   ===================================================================== */

.main-content {
  flex: 1;
  display: flex;
  flex-direction: column;
  position: relative;
  background-color: var(--bg-deep);
  min-width: 0;
}

.sidebar-toggle-btn {
  position: absolute;
  top: 1rem;
  right: 1rem;
  background: transparent;
  border: none;
  color: var(--text-muted);
  cursor: pointer;
  z-index: 10;
  padding: 8px;
  border-radius: 8px;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.2s ease;
}

.sidebar-toggle-btn:hover {
  background: var(--surface-hover);
  color: var(--text-secondary);
}

/* =====================================================================
   Welcome Screen — The Hero as a Thesis
   A research question, not a generic greeting
   ===================================================================== */

.welcome-screen {
  flex: 1;
  display: flex;
  flex-direction: column;
  justify-content: center;
  align-items: center;
  padding: 2rem;
}

.main-content.centered-layout {
  justify-content: center;
  align-items: center;
  overflow-y: auto;
}

.main-content.centered-layout .welcome-screen {
  flex: 0 0 auto;
  padding-bottom: 1rem;
}

.main-content.centered-layout .input-footer {
  width: 100%;
  max-width: 100%;
  padding: 0;
  background: transparent;
  justify-content: center;
}

.welcome-text {
  text-align: center;
  margin-bottom: 1.5rem;
}

.welcome-text h1 {
  font-family: 'Space Grotesk', 'Inter', sans-serif;
  font-size: 3.2rem;
  font-weight: 600;
  letter-spacing: -0.03em;
  background: linear-gradient(135deg, var(--accent-amber) 0%, var(--accent-teal) 100%);
  -webkit-background-clip: text;
  -webkit-text-fill-color: transparent;
  background-clip: text;
  margin: 0;
  line-height: 1.15;
}

.welcome-text h2 {
  font-family: 'Inter', sans-serif;
  font-size: 1.25rem;
  font-weight: 400;
  color: var(--text-secondary);
  margin: 0.75rem 0 0 0;
  line-height: 1.4;
  letter-spacing: 0.01em;
}

/* Subtle amber underglow on welcome — the signature moment */
.welcome-text::after {
  content: '';
  display: block;
  width: 48px;
  height: 2px;
  background: var(--accent-amber-dim);
  margin: 1.25rem auto 0;
  border-radius: 1px;
  opacity: 0.7;
}

/* =====================================================================
   Chat Area
   ===================================================================== */

.chat-scroll-area {
  flex: 1;
  overflow-y: auto;
  padding: 1.5rem 1rem;
}

.chat-container {
  max-width: 800px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 2rem;
}

.message-wrapper {
  display: flex;
  flex-direction: column;
  width: 100%;
}

/* User Message */
.message-user {
  align-self: flex-end;
  max-width: 70%;
}

.msg-content {
  background-color: var(--user-msg-bg);
  padding: 12px 18px;
  border-radius: 16px;
  border-bottom-right-radius: 6px;
  line-height: 1.6;
  font-size: 0.95rem;
  color: var(--text-primary);
  border: 1px solid var(--border-subtle);
}

/* AI Message */
.message-ai {
  align-self: flex-start;
  width: 100%;
  display: flex;
  gap: 0.85rem;
}

.ai-avatar {
  flex-shrink: 0;
  width: 30px;
  height: 30px;
  margin-top: 2px;
  position: relative;
}

/* AI Avatar SVG — amber-teal gradient star */
.ai-avatar svg {
  width: 30px;
  height: 30px;
}

.ai-content-wrapper {
  flex: 1;
  min-width: 0;
}

/* Markdown */
.markdown-body {
  line-height: 1.65;
  font-size: 0.95rem;
  color: var(--text-primary);
}

.markdown-body pre {
  background: var(--surface-base);
  padding: 1rem 1.2rem;
  border-radius: 8px;
  overflow-x: auto;
  border: 1px solid var(--border-subtle);
  font-family: 'JetBrains Mono', 'Consolas', monospace;
  font-size: 0.85rem;
  line-height: 1.55;
}

.markdown-body code {
  font-family: 'JetBrains Mono', 'Consolas', monospace;
  font-size: 0.85em;
}

.markdown-body p {
  margin: 0.5em 0;
}

.markdown-body h1, .markdown-body h2, .markdown-body h3 {
  font-family: 'Space Grotesk', 'Inter', sans-serif;
  letter-spacing: -0.01em;
  margin: 1.2em 0 0.4em;
}

.markdown-body h1 { font-size: 1.4rem; font-weight: 600; }
.markdown-body h2 { font-size: 1.15rem; font-weight: 600; }
.markdown-body h3 { font-size: 1rem; font-weight: 500; }

.markdown-body a {
  color: var(--accent-teal);
  text-decoration: none;
  border-bottom: 1px solid transparent;
  transition: border-color 0.2s;
}

.markdown-body a:hover {
  border-bottom-color: var(--accent-teal-dim);
}

.markdown-body blockquote {
  border-left: 3px solid var(--accent-amber-dim);
  margin: 0.75em 0;
  padding: 0.4em 1em;
  color: var(--text-secondary);
  background: rgba(212, 163, 91, 0.04);
  border-radius: 0 4px 4px 0;
}

.markdown-body ul, .markdown-body ol {
  padding-left: 1.5em;
}

.markdown-body li {
  margin: 0.25em 0;
}

/* Thinking indicator */
.typing-indicator {
  color: var(--text-muted);
  font-style: italic;
  animation: pulse-text 1.8s ease-in-out infinite;
}

@keyframes pulse-text {
  0%, 100% { opacity: 0.4; }
  50% { opacity: 1; }
}

/* =====================================================================
   Process Section — Search Trail (collapsible)
   ===================================================================== */

.process-section {
  margin-bottom: 1rem;
}

.process-section summary {
  cursor: pointer;
  color: var(--text-secondary);
  font-size: 0.8rem;
  list-style: none;
  display: flex;
  align-items: center;
  gap: 0.5rem;
  padding: 0.45rem 0.75rem;
  border-radius: 6px;
  transition: background 0.15s ease;
  user-select: none;
}

.process-section summary:hover {
  background: var(--surface-raised);
  color: var(--text-primary);
}

/* Radar Pulse Spinner — the signature interaction */
.spinner {
  width: 10px;
  height: 10px;
  border: 1.5px solid var(--accent-amber);
  border-radius: 50%;
  position: relative;
  animation: radar-pulse 1.4s ease-out infinite;
}

.spinner::before {
  content: '';
  position: absolute;
  inset: -3px;
  border: 1px solid var(--accent-amber-dim);
  border-radius: 50%;
  opacity: 0;
  animation: radar-ring 1.4s ease-out infinite;
}

@keyframes radar-pulse {
  0% { box-shadow: 0 0 0 0 rgba(212, 163, 91, 0.5); }
  50% { box-shadow: 0 0 0 6px rgba(212, 163, 91, 0); }
  100% { box-shadow: 0 0 0 0 rgba(212, 163, 91, 0); }
}

@keyframes radar-ring {
  0% { opacity: 0; transform: scale(0.8); }
  50% { opacity: 0.6; }
  100% { opacity: 0; transform: scale(2.2); }
}

.process-steps {
  background: var(--surface-base);
  border-radius: 8px;
  padding: 0.5rem;
  margin-top: 0.5rem;
  border: 1px solid var(--border-subtle);
}

.step-item {
  padding: 0.5rem 0.6rem;
  border-left: 2px solid var(--border-active);
  margin: 0 0 0.35rem 0.5rem;
  transition: border-color 0.2s;
}

.step-item:last-child { margin-bottom: 0; }

.step-item:hover {
  border-left-color: var(--accent-amber-dim);
}

.step-header {
  font-size: 0.8rem;
  font-weight: 500;
  color: var(--text-primary);
  display: flex;
  align-items: center;
  gap: 0.5rem;
}

.step-icon {
  font-size: 0.75rem;
}

.step-details pre {
  margin: 0.5rem 0 0 0;
  font-size: 0.72rem;
  color: var(--text-muted);
  background: var(--bg-deep);
  padding: 0.5rem 0.65rem;
  border-radius: 4px;
  overflow-x: auto;
  font-family: 'JetBrains Mono', 'Consolas', monospace;
  border: 1px solid var(--border-subtle);
}

/* =====================================================================
   Files Grid
   ===================================================================== */

.files-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 0.65rem;
  margin-top: 1rem;
}

.file-card {
  display: flex;
  align-items: center;
  gap: 0.65rem;
  background: var(--surface-raised);
  padding: 0.65rem 1rem;
  border-radius: 8px;
  text-decoration: none;
  color: var(--text-primary);
  border: 1px solid var(--border-subtle);
  transition: all 0.2s ease;
  min-width: 150px;
}

.file-card:hover {
  background: var(--surface-hover);
  border-color: var(--border-active);
  transform: translateY(-1px);
}

.file-icon {
  font-size: 1.1rem;
}

.file-info {
  display: flex;
  flex-direction: column;
}

.file-name {
  font-weight: 500;
  font-size: 0.85rem;
}

.file-type {
  font-size: 0.7rem;
  color: var(--text-muted);
}

/* =====================================================================
   System Message
   ===================================================================== */

.message-system {
  text-align: center;
  font-size: 0.78rem;
  color: var(--text-muted);
  margin: 1rem 0;
  padding: 0.4rem 1rem;
}

.spacer-bottom { height: 80px; }

/* =====================================================================
   Input Footer
   ===================================================================== */

.input-footer {
  background: linear-gradient(to top, var(--bg-deep) 60%, transparent);
  padding: 0.75rem 2rem 1.5rem 2rem;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0.6rem;
}

.input-container {
  width: 100%;
  max-width: 800px;
  background: var(--surface-base);
  border-radius: 28px;
  display: flex;
  align-items: center;
  padding: 0.4rem 0.75rem;
  transition: background 0.2s ease, box-shadow 0.2s ease;
  border: 1px solid var(--border-subtle);
}

.input-container:focus-within {
  background: var(--surface-raised);
  border-color: var(--border-active);
  box-shadow: 0 0 0 3px rgba(212, 163, 91, 0.06);
}

textarea {
  flex: 1;
  background: transparent;
  border: none;
  color: var(--text-primary);
  font-size: 0.95rem;
  padding: 8px 4px;
  resize: none;
  height: 24px;
  max-height: 200px;
  font-family: 'Inter', sans-serif;
  outline: none;
}

textarea::placeholder {
  color: var(--text-muted);
}

.send-btn {
  background: none;
  border: none;
  color: var(--accent-amber);
  cursor: pointer;
  padding: 8px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.2s ease;
}

.send-btn:disabled {
  color: var(--text-muted);
  cursor: default;
}

.send-btn:not(:disabled):hover {
  background: rgba(212, 163, 91, 0.1);
}

.send-btn:not(:disabled):active {
  transform: scale(0.92);
}

.upload-btn {
  background: none;
  border: none;
  color: var(--text-secondary);
  cursor: pointer;
  padding: 8px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  margin-right: 2px;
  transition: all 0.2s ease;
}

.upload-btn:hover {
  background: var(--surface-hover);
  color: var(--text-primary);
}

.upload-btn:disabled {
  color: var(--text-muted);
  cursor: default;
}

.footer-text {
  font-size: 0.7rem;
  color: var(--text-muted);
  text-align: center;
}

/* =====================================================================
   File Preview Chips
   ===================================================================== */

.file-preview-container {
  width: 100%;
  max-width: 800px;
  display: flex;
  justify-content: flex-start;
  padding-left: 0.5rem;
  flex-wrap: wrap;
  gap: 0.5rem;
}

.file-preview-chip {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  background: var(--surface-raised);
  padding: 0.4rem 0.7rem;
  border-radius: 8px;
  border: 1px solid var(--border-subtle);
  font-size: 0.85rem;
  color: var(--text-primary);
  animation: slideUp 0.25s ease-out;
}

@keyframes slideUp {
  from { opacity: 0; transform: translateY(8px); }
  to { opacity: 1; transform: translateY(0); }
}

.file-preview-icon { font-size: 0.9rem; }

.file-preview-name {
  max-width: 180px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.file-remove-btn {
  background: none;
  border: none;
  color: var(--text-muted);
  cursor: pointer;
  font-size: 1.1rem;
  padding: 0 3px;
  line-height: 1;
  border-radius: 4px;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.15s;
}

.file-remove-btn:hover {
  background: rgba(224, 85, 106, 0.15);
  color: var(--status-error);
}

/* =====================================================================
   Right Sidebar — Research Outputs
   ===================================================================== */

.file-sidebar {
  width: 300px;
  background-color: var(--surface-base);
  border-left: 1px solid var(--border-subtle);
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
}

.sidebar-header {
  padding: 1rem;
  border-bottom: 1px solid var(--border-subtle);
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.sidebar-header h3 {
  margin: 0;
  font-size: 0.9rem;
  font-weight: 600;
  font-family: 'Space Grotesk', 'Inter', sans-serif;
  letter-spacing: 0.01em;
  color: var(--text-primary);
}

.close-btn {
  background: none;
  border: none;
  color: var(--text-muted);
  font-size: 1.4rem;
  cursor: pointer;
  padding: 0;
  line-height: 1;
  transition: color 0.15s;
}

.close-btn:hover {
  color: var(--text-primary);
}

.file-list {
  flex: 1;
  overflow-y: auto;
  padding: 0.75rem;
}

.empty-files {
  color: var(--text-muted);
  text-align: center;
  font-size: 0.8rem;
  margin-top: 2rem;
}

.file-item {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  margin-bottom: 0.35rem;
}

.file-link {
  flex: 1;
  display: flex;
  align-items: center;
  gap: 0.65rem;
  padding: 0.65rem 0.75rem;
  border-radius: 8px;
  color: var(--text-primary);
  text-decoration: none;
  font-size: 0.85rem;
  transition: background 0.15s ease;
  border: 1px solid transparent;
}

.file-link:hover {
  background: var(--surface-raised);
  border-color: var(--border-subtle);
}

.folder-btn {
  background: transparent;
  border: 1px solid var(--border-subtle);
  color: var(--text-secondary);
  cursor: pointer;
  padding: 0.4rem 0.6rem;
  border-radius: 6px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 0.9rem;
  transition: all 0.2s ease;
}

.folder-btn:hover {
  background: var(--surface-hover);
  color: var(--text-primary);
  border-color: var(--border-active);
}

.file-name-text {
  font-size: 0.85rem;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* =====================================================================
   Focus & Accessibility
   ===================================================================== */

*:focus-visible {
  outline: 2px solid var(--accent-amber-dim);
  outline-offset: 2px;
  border-radius: 4px;
}

/* Respect reduced motion */
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after {
    animation-duration: 0.01ms !important;
    animation-iteration-count: 1 !important;
    transition-duration: 0.01ms !important;
  }
}
</style>
