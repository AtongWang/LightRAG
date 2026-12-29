/**
 * 聊天界面组件
 * 支持多模态输入（文本+图片）的智能问答界面
 */

import { useState, useRef, useEffect } from 'react'
import { ArrowRight, ArrowUp, BookOpen, Check, ChevronDown, ImageIcon, Library, LoaderCircle, Search, SlidersHorizontal, Sparkles, Square, SquarePen, X } from 'lucide-react'
import { Link, useLocation } from 'react-router-dom'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { useAuthStore, useProjectStore, useSettingsStore } from '@/stores'
import { cn } from '@/lib/utils'
import { projectAgentStream, QueryMode, QueryDataResponse, deleteChatSession, importChatSession,
  listChatSessions, readChatSession, renameChatSession, saveChatDraft } from '@/api/lightrag'
import { readAgentStream, type Draft, type Source, type StoredTurn, type ChatSession } from './agentStream'
import { Artwork } from './Artwork'
import { SessionMenu } from './SessionMenu'
import { restoreEvidence, type Evidence } from './evidenceCache'
import { toast } from 'sonner'
import Button from '@/components/ui/Button'
import { ChatMarkdown } from './ChatMarkdown'
import { splitReasoning } from '@/utils/reasoning'
import { MultimodalImage, MultimodalTable, MultimodalEquation } from '@/components/multimodal'
import 'katex/dist/katex.min.css'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/Tabs'
import { Badge } from '@/components/ui/Badge'
/** 多模态内容引用 */
interface MultimodalReference {
  type: 'image' | 'table' | 'equation' | 'audio' | 'video' | 'generic'
  chunk_id?: string
  asset_id?: string
  asset_url?: string
  description?: string
  source_file?: string
  // 图片数据
  image_data?: string
  // 表格数据
  table_data?: string
  table_html?: string
  // 公式数据
  equation_latex?: string
}

type InlineBlock =
  | { type: 'text'; content: string }
  | { type: 'multimodal'; items: MultimodalReference[] }

const normalizeText = (value?: string) =>
  (value || '')
    .toLowerCase()
    .replace(/[\s\p{P}\p{S}]+/gu, '')

function enrichMultimodalItems(
  items: MultimodalReference[],
  fallback?: MultimodalReference[]
): MultimodalReference[] {
  if (!fallback || fallback.length === 0) return items

  const matchBy = (item: MultimodalReference) => {
    // 1. Match by chunk_id with normalization (handles slight formatting differences from LLM)
    if (item.chunk_id) {
      const normalizedChunkId = normalizeText(item.chunk_id)
      const exactMatch = fallback.find(candidate => candidate.chunk_id === item.chunk_id)
      if (exactMatch) return exactMatch
      // Try normalized match
      const normalizedMatch = fallback.find(candidate =>
        candidate.chunk_id && normalizeText(candidate.chunk_id) === normalizedChunkId
      )
      if (normalizedMatch) return normalizedMatch
    }
    // 2. Match by asset_id
    if (item.asset_id) {
      return fallback.find(candidate => candidate.asset_id === item.asset_id)
    }
    // 3. Match by source_file + type
    if (item.source_file && item.type) {
      return fallback.find(
        candidate => candidate.type === item.type && candidate.source_file === item.source_file
      )
    }
    // 4. Match by description similarity + type
    if (item.description && item.type) {
      const needle = normalizeText(item.description)
      return fallback.find(candidate => {
        if (candidate.type !== item.type || !candidate.description) return false
        const haystack = normalizeText(candidate.description)
        return needle.length > 0 && (haystack.includes(needle) || needle.includes(haystack))
      })
    }
    // 5. Fallback: if only one item in fallback of matching type, use it
    if (item.type && item.type !== 'generic') {
      const typeMatches = fallback.filter(candidate => candidate.type === item.type)
      if (typeMatches.length === 1) return typeMatches[0]
    }
    // 6. Ultimate fallback: if only one item in fallback total, use it
    if (fallback.length === 1) return fallback[0]
    return undefined
  }

  return items.map(item => {
    const fallbackItem = matchBy(item)
    if (!fallbackItem) return item
    return {
      ...fallbackItem,
      ...item,
      type: item.type === 'generic' ? fallbackItem.type : item.type,
      chunk_id: item.chunk_id ?? fallbackItem.chunk_id,
      asset_id: item.asset_id ?? fallbackItem.asset_id,
      asset_url: item.asset_url ?? fallbackItem.asset_url,
      image_data: item.image_data ?? fallbackItem.image_data,
      table_data: item.table_data ?? fallbackItem.table_data,
      table_html: item.table_html ?? fallbackItem.table_html,
      equation_latex: item.equation_latex ?? fallbackItem.equation_latex,
      description: item.description ?? fallbackItem.description,
      source_file: item.source_file ?? fallbackItem.source_file
    }
  })
}

function splitTextByAnchors(text: string): InlineBlock[] {
  const blocks: InlineBlock[] = []
  const pattern = /\[\[MM:([^\]]+)\]\]/g
  let lastIndex = 0
  let match: RegExpExecArray | null

  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIndex) {
      blocks.push({ type: 'text', content: text.slice(lastIndex, match.index) })
    }
    const chunkId = match[1].trim()
    if (chunkId) {
      blocks.push({
        type: 'multimodal',
        items: [{ type: 'generic', chunk_id: chunkId }]
      })
    }
    lastIndex = pattern.lastIndex
  }

  if (lastIndex < text.length) {
    blocks.push({ type: 'text', content: text.slice(lastIndex) })
  }

  return blocks
}

function parseInlineMultimodalBlocks(content: string): InlineBlock[] {
  const lines = content.split('\n')
  const blocks: InlineBlock[] = []
  let buffer: string[] = []
  let i = 0

  const flushBuffer = () => {
    if (buffer.length > 0) {
      const bufferedText = buffer.join('\n')
      const anchorBlocks = splitTextByAnchors(bufferedText)
      blocks.push(...anchorBlocks)
      buffer = []
    }
  }

  const isMultimodalHeader = (value: string) =>
    /^\s*#{0,6}\s*(Multimodal|多模态)(内容)?\s*[:：]?/i.test(value) ||
    /^\s*(Multimodal|多模态)(内容)?\s*[:：]?/i.test(value)

  const isSectionHeader = (value: string) =>
    /^\s*#{1,6}\s+/.test(value) || /^\s*(参考文献|References)\b/i.test(value)

  const parseMultimodalJson = (jsonText: string): MultimodalReference[] | null => {
    try {
      const parsed = JSON.parse(jsonText.trim())
      if (parsed && Array.isArray(parsed.items)) {
        return parsed.items.map((item: any) => ({
          type: item.type || 'generic',
          asset_id: item.asset_id,
          asset_url: item.asset_url,
          description: item.description,
          source_file: item.source_file,
          image_data: item.image_data,
          table_data: item.table_markdown || item.table_data,
          table_html: item.table_html,
          equation_latex: item.equation_latex
        }))
      }
    } catch {
      return null
    }
    return null
  }

  while (i < lines.length) {
    const line = lines[i]
    const trimmedLine = line.trim()
    if (trimmedLine.startsWith('```') && trimmedLine.toLowerCase().includes('json')) {
      const rawLines: string[] = [line]
      let jsonText = ''
      i += 1
      while (i < lines.length && !lines[i].trim().startsWith('```')) {
        jsonText += `${lines[i]}\n`
        rawLines.push(lines[i])
        i += 1
      }
      if (i < lines.length && lines[i].trim().startsWith('```')) {
        rawLines.push(lines[i])
        i += 1
      }
      const fencedItems = parseMultimodalJson(jsonText)
      if (fencedItems && fencedItems.length > 0) {
        flushBuffer()
        blocks.push({ type: 'multimodal', items: fencedItems })
      } else {
        buffer.push(...rawLines)
      }
      continue
    }

    if (trimmedLine.startsWith('{') && trimmedLine.includes('"items"')) {
      const inlineItems = parseMultimodalJson(trimmedLine)
      if (inlineItems && inlineItems.length > 0) {
        flushBuffer()
        blocks.push({ type: 'multimodal', items: inlineItems })
        i += 1
        continue
      }
    }

    if (!isMultimodalHeader(line)) {
      buffer.push(line)
      i += 1
      continue
    }

    const rawLines: string[] = [line]
    i += 1
    while (i < lines.length && lines[i].trim() === '') {
      rawLines.push(lines[i])
      i += 1
    }

    let jsonText = ''
    const inlineJsonStart = line.indexOf('{')
    if (inlineJsonStart >= 0) {
      jsonText = line.slice(inlineJsonStart)
    }
    if (i < lines.length && lines[i].trim().startsWith('```')) {
      rawLines.push(lines[i])
      i += 1
      while (i < lines.length && !lines[i].trim().startsWith('```')) {
        jsonText += `${lines[i]}\n`
        rawLines.push(lines[i])
        i += 1
      }
      if (i < lines.length && lines[i].trim().startsWith('```')) {
        rawLines.push(lines[i])
        i += 1
      }
    } else if (!jsonText) {
      while (
        i < lines.length &&
        lines[i].trim() !== '' &&
        !isSectionHeader(lines[i]) &&
        !isMultimodalHeader(lines[i])
      ) {
        jsonText += `${lines[i]}\n`
        rawLines.push(lines[i])
        i += 1
      }
    }

    const parsedItems = parseMultimodalJson(jsonText)

    if (parsedItems && parsedItems.length > 0) {
      flushBuffer()
      blocks.push({ type: 'multimodal', items: parsedItems })
    } else {
      buffer.push(...rawLines)
    }
  }

  flushBuffer()
  return blocks
}

const modes = [
  { value: 'agent', label: '智能助手', icon: Sparkles, description: '优先检索项目，也可使用通用知识' },
  { value: 'ask', label: '只读问答', icon: BookOpen, description: '查阅项目资料并标注出处' },
  { value: 'research', label: '深度研究', icon: Search, description: '多轮查找与对比证据' },
  { value: 'image', label: '图片创作', icon: ImageIcon, description: '先拟定画面，再确认生成' }
] as const
const suggestions = [
  { label: '梳理历史', question: '请梳理这个项目主题的历史沿革，按时间列出关键事件。', value: 'agent', icon: BookOpen },
  { label: '对比资料', question: '请对比项目资料中的不同观点，列出异同与出处。', value: 'research', icon: Search },
  { label: '设计图案', question: '请参考项目中的色彩和纹样，设计一幅丝绸图案。', value: 'image', icon: ImageIcon }
] as const
const retrievalNames = { mix: '图谱与文档', local: '实体', global: '关系', hybrid: '综合图谱', naive: '原文', bypass: '不检索' }
const sourceLabel = { empty: '项目暂无资料', miss: '项目未命中', direct: '未检索项目', project: '已检索项目' }

interface ChatMessage {
  turnId?: string
  id: string
  role: 'user' | 'assistant' | 'system'
  content: string
  timestamp: Date
  step?: string
  source?: Source
  draft?: Draft
  parent?: string
  generated?: boolean
  multimodal?: MultimodalReference[]
  retrievalData?: Pick<QueryDataResponse, 'data'>
  mode?: typeof modes[number]['value']
}

function evidenceFields(event: Evidence) {
  return {
    retrievalData: { data: event.data },
    multimodal: event.media.map(item => ({
      ...item, type: item.content_type, chunk_id: item.content_id, table_data: item.table_markdown
    }))
  }
}

function transcript(turns: StoredTurn[]): ChatMessage[] {
  return turns.flatMap<ChatMessage>(turn => {
    const timestamp = new Date(turn.timestamp)
    return [
      { id: turn.id + '-user', timestamp, role: 'user', content: turn.question },
      {
        id: turn.id, turnId: turn.id, timestamp,
        role: turn.interrupted ? 'system' : 'assistant',
        content: turn.interrupted ? [turn.text, '回答未完成'].filter(Boolean).join('\n\n') : turn.text ?? '',
        source: turn.source, mode: turn.mode, draft: turn.draft, generated: turn.generated, parent: turn.parent,
        ...turn.data ? evidenceFields({ data: turn.data, media: turn.media ?? [] }) : {}
      }
    ]
  })
}

export function ChatInterface() {
  const { currentProject } = useProjectStore()
  const username = useAuthStore(state => state.username)
  if (!currentProject) return null
  const storageKey = JSON.stringify(['project-agent', username, currentProject.project_id])
  return <ProjectConversation key={storageKey} project={currentProject.project_id} name={currentProject.name} storageKey={storageKey} />
}

function ProjectConversation({ project, name, storageKey }: { project: string; name: string; storageKey: string }) {
  const { querySettings } = useSettingsStore()
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const { state } = useLocation()
  const [inputText, setInputText] = useState<string>(state?.question ?? '')
  const [menu, setMenu] = useState(false)
  const { projects, currentProject, fetchProjects } = useProjectStore()
  const count = currentProject?.stats?.document_count
  const last = messages[messages.length - 1]
  const empty = last?.source === 'empty' || (count === 0 && last?.source !== 'project')
  const alternative = projects.find(p => p.project_id !== project && p.stats?.document_count)
  const lastQuestion = messages.slice().reverse().find(m => m.role === 'user')?.content ?? ''
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const follow = useRef(true)
  useEffect(() => { if (!projects.length) void fetchProjects() }, [projects.length, fetchProjects])
  const [parent, setParent] = useState<string>()
  const [loading, setLoading] = useState(false)
  const [mode, setMode] = useState<'agent' | 'ask' | 'research' | 'image'>('agent')
  const [retrieval, setRetrieval] = useState<QueryMode | ''>('')
  const [retrievalOpen, setRetrievalOpen] = useState<Record<string, boolean>>({})
  const messagesContainerRef = useRef<HTMLDivElement>(null)
  const abortControllerRef = useRef<AbortController | null>(null)
  const selectedMode = modes.find(m => m.value === mode)!
  const ModeIcon = selectedMode.icon

  useEffect(() => () => abortControllerRef.current?.abort(), [])

  const [sessions, setSessions] = useState<ChatSession[]>([])
  const [active, setActive] = useState<string>()
  const [restoring, setRestoring] = useState(true)
  const [historyError, setHistoryError] = useState(false)
  const [retry, setRetry] = useState(0)
  const activeKey = storageKey + ':active'

  const showSession = (id: string | undefined, items: ChatMessage[]) => {
    follow.current = true
    setActive(id)
    setMessages(items)
    setRetrievalOpen({})
    setParent(undefined)
    try {
      if (id) localStorage.setItem(activeKey, id)
      else localStorage.removeItem(activeKey)
    } catch { /* The server still keeps the transcript. */ }
  }

  useEffect(() => {
    let cancelled = false
    async function restore() {
      setRestoring(true)
      setHistoryError(false)
      try {
        let list = await listChatSessions(project)
        if (cancelled) return
        let preferred: string | null = null
        let legacy: ChatMessage[] = []
        try {
          preferred = localStorage.getItem(activeKey)
          legacy = JSON.parse(sessionStorage.getItem(storageKey) ?? '[]')
        } catch { /* Browser storage may be disabled. */ }
        if (legacy.length) {
          try {
            const replies = legacy.filter(m => m.role !== 'user')
            const cached = await restoreEvidence(storageKey, replies.map(m => m.id))
            const turns = legacy.flatMap((m, i) => {
              if (m.role !== 'user' || legacy[i + 1]?.role === 'user' || !legacy[i + 1]) return []
              const reply = legacy[i + 1]
              return [{
                timestamp: m.timestamp, question: m.content, mode: reply.mode ?? 'agent',
                text: reply.content, parent: reply.parent, source: reply.source,
                draft_id: reply.draft?.draft, edit: reply.draft, ...cached.get(reply.id)
              }]
            })
            if (turns.length * 2 !== legacy.length) throw new Error('旧会话包含未配对的消息')
            if (!cancelled) {
              const imported = await importChatSession(project, turns)
              if (cancelled) return
              list = [imported, ...list.filter(s => s.id !== imported.id)]
              preferred = imported.id
              sessionStorage.removeItem(storageKey)
            }
          } catch {
            if (!cancelled) toast.error('旧对话迁移失败，原记录已保留在此标签页')
          }
        }
        const current = list.find(s => s.id === preferred) ?? list[0]
        const items = current ? await readChatSession(project, current.id) : []
        if (!cancelled) {
          setSessions(list)
          showSession(current?.id, transcript(items))
        }
      } catch {
        if (!cancelled) setHistoryError(true)
      } finally {
        if (!cancelled) setRestoring(false)
      }
    }
    void restore()
    return () => { cancelled = true }
  }, [project, storageKey, activeKey, retry])

  const draftQueue = useRef(Promise.resolve())
  const switchSession = async (id: string) => {
    setRestoring(true)
    try {
      await draftQueue.current
      const turns = await readChatSession(project, id)
      showSession(id, transcript(turns))
      setInputText('')
    } catch { toast.error('对话加载失败，请重试') }
    finally { setRestoring(false) }
  }

  const editDraft = (message: ChatMessage, fields: Partial<Draft>) => {
    if (!message.draft || !message.turnId || !active) return
    const draft = { ...message.draft, ...fields }
    setMessages(prev => prev.map(m => m.id === message.id ? { ...m, draft } : m))
    const turn = message.turnId
    draftQueue.current = draftQueue.current.then(() => saveChatDraft(project, active, turn, draft))
      .catch(() => { toast.error('草稿修改未保存，请重试') })
  }

  useEffect(() => {
    if (follow.current) scrollToBottom()
  }, [messages])

  const scrollToBottom = () => {
    const container = messagesContainerRef.current
    if (!container) return
    container.scrollTo({ top: container.scrollHeight, behavior: 'instant' })
  }

  // Check if content has inline multimodal blocks that can actually be rendered
  // (i.e., after enrichment they have renderable properties like asset_id, image_data, etc.)
  const hasRenderableInlineMultimodal = (content: string, multimodal?: MultimodalReference[]) => {
    const blocks = parseInlineMultimodalBlocks(content)
    for (const block of blocks) {
      if (block.type === 'multimodal') {
        const enriched = enrichMultimodalItems(block.items, multimodal)
        const renderable = enriched.filter(item =>
          Boolean(item.asset_id || item.asset_url || item.image_data ||
                  item.table_html || item.table_data || item.equation_latex)
        )
        if (renderable.length > 0) return true
      }
    }
    return false
  }


  const renderMultimodalItems = (items: MultimodalReference[], keyPrefix: string) => {
    const renderableItems = items.filter(item =>
      Boolean(
        item.asset_id || item.asset_url || item.image_data ||
        item.table_html || item.table_data ||
        item.equation_latex
      )
    )

    if (renderableItems.length === 0) return null

    return (
      <div className="space-y-4">
        {renderableItems.map((item, index) => (
          <div
            key={`${keyPrefix}-${item.chunk_id || item.asset_id || index}`}
            className="space-y-2"
          >
            {item.type === 'image' && (
              <MultimodalImage
                assetId={item.asset_id}
                src={item.asset_url}
                base64Data={item.image_data}
                alt={item.description}
                maxHeight={240}
              />
            )}

            {item.type === 'table' && (
              <MultimodalTable
                htmlData={item.table_html}
                markdownData={item.table_data}
                maxHeight={220}
                expandable
              />
            )}

            {item.type === 'equation' && item.equation_latex && (
              <MultimodalEquation latex={item.equation_latex} />
            )}

            {(item.description || item.source_file) && (
              <div className="text-xs text-gray-500 dark:text-gray-400">
                {item.description && <span>{item.description}</span>}
                {item.description && item.source_file && <span className="mx-1">·</span>}
                {item.source_file && <span>{item.source_file}</span>}
              </div>
            )}
          </div>
        ))}
      </div>
    )
  }

  // 构建对话历史（排除系统消息和欢迎消息）
  const handleSend = async () => {
    const query = inputText.trim()
    if (!query || restoring || historyError || abortControllerRef.current) return
    const controller = new AbortController()
    abortControllerRef.current = controller
    const id = Date.now() + '-' + crypto.getRandomValues(new Uint32Array(1))[0]
    const timestamp = new Date()
    setMessages(prev => [...prev,
      { id: id + '-user', role: 'user', content: query, timestamp },
      { id, role: 'assistant', content: '', timestamp, parent, mode }
    ])
    setInputText('')
    setParent(undefined)
    follow.current = true
    setLoading(true)
    const update = (change: (m: ChatMessage) => Partial<ChatMessage>) => {
      setMessages(prev => prev.map(m => m.id === id ? { ...m, ...change(m) } : m))
    }
    try {
      const history = messages.filter(m => m.role !== 'system')
        .slice(-12).map(m => ({
          role: m.role, content: (m.draft?.prompt ?? splitReasoning(m.content).answer).slice(-8000)
        }))
      const stream = await projectAgentStream(project, {
        query, mode, history, session_id: active, parent, retrieval: retrieval || undefined,
        top_k: querySettings.top_k, chunk_top_k: querySettings.chunk_top_k,
        max_total_tokens: querySettings.max_total_tokens,
        enable_rerank: querySettings.enable_rerank
      }, controller.signal)
      await readAgentStream(stream, event => {
        if ('session' in event) {
          setActive(event.session.id)
          setSessions(prev => [event.session, ...prev.filter(s => s.id !== event.session.id)])
          update(() => ({ turnId: event.turn_id }))
          try { localStorage.setItem(activeKey, event.session.id) } catch { /* optional */ }
        } else if ('text' in event) update(m => ({ content: m.content + event.text }))
        else if ('step' in event) update(() => ({ step: event.step }))
        else if ('source' in event) update(() => ({ source: event.source }))
        else if ('draft' in event) update(() => ({ draft: event }))
        else update(() => evidenceFields(event))
      })
    } catch (error) {
      const reason = controller.signal.aborted ? '已停止' : error instanceof Error ? error.message : '任务失败'
      update(m => ({ content: [m.content, reason].filter(Boolean).join('\n\n'), role: 'system' }))
    } finally {
      setLoading(false)
      abortControllerRef.current = null
    }
  }

  const handleKeyPress = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault()
      handleSend()
    }
  }

  return (
    <div className="flex min-h-0 w-full flex-1 flex-col bg-background font-['Microsoft_YaHei','PingFang_SC',sans-serif] text-foreground">
      <header className="flex items-center justify-between gap-3 border-b bg-card px-4 py-2.5 sm:px-6">
        <Popover>
          <PopoverTrigger asChild>
            <button disabled={loading} className="flex min-w-0 items-center gap-2 rounded-lg px-2 py-2 text-sm hover:bg-muted" aria-label="切换问答项目">
              <Library className="size-4 shrink-0 text-[hsl(var(--jade-dark))]" />
              <span className="truncate font-medium">{name}</span>
              {count != null && <span className="shrink-0 text-xs text-muted-foreground">{count} 份文档</span>}
              <ChevronDown className="size-4 shrink-0 text-muted-foreground" />
            </button>
          </PopoverTrigger>
          <PopoverContent align="start" avoidCollisions collisionPadding={10} className="max-h-80 w-72 overflow-y-auto rounded-xl p-2">
            <p className="px-3 py-2 text-xs text-muted-foreground">切换项目，保留输入框内容</p>
            {projects.map(p => <Link key={p.project_id} className="flex items-center gap-2 rounded-lg px-3 py-2 text-sm hover:bg-muted"
              to={`/projects/${p.project_id}/chat`} state={{ question: inputText }}>
              <span className="flex-1 truncate">{p.name}</span>
              <span className="text-xs text-muted-foreground">{p.stats?.document_count ?? '—'} 份</span>
              {p.project_id === project && <Check className="size-4 text-primary" />}
            </Link>)}
          </PopoverContent>
        </Popover>
        <div className="flex shrink-0 items-center gap-1">
          <SessionMenu sessions={sessions} active={active} disabled={loading || restoring || historyError}
            refresh={() => void listChatSessions(project).then(setSessions).catch(() => toast.error('对话列表刷新失败'))}
            select={switchSession}
            rename={async (id, title) => {
              try {
                await renameChatSession(project, id, title)
                setSessions(prev => prev.map(s => s.id === id ? { ...s, title } : s))
              } catch { toast.error('重命名失败') }
            }}
            remove={async id => {
              try {
                await deleteChatSession(project, id)
                setSessions(prev => prev.filter(s => s.id !== id))
                if (active === id) { showSession(undefined, []); setInputText('') }
              } catch { toast.error('删除失败') }
            }} />
          <Button variant="ghost" size="sm" disabled={loading || restoring || historyError || messages.length === 0}
            onClick={() => { showSession(undefined, []); setInputText(''); inputRef.current?.focus() }}>
            <SquarePen />新对话
          </Button>
        </div>
      </header>
      {historyError && <div role="alert" className="p-3 text-center text-sm text-destructive">
        历史对话加载失败，请确认后端已更新并重启。
        <button className="ml-2 underline" onClick={() => setRetry(n => n + 1)}>重新加载</button>
      </div>}
      {empty && retrieval !== 'bypass' && <div className="flex flex-wrap items-center justify-center gap-x-4 gap-y-1 border-b bg-amber-50 px-4 py-2 text-xs text-amber-900 dark:bg-amber-950 dark:text-amber-100">
        <span>本项目暂无可检索资料{mode === 'agent' || mode === 'image' ? '，将使用通用知识' : ''}</span>
        {alternative && <Link className="inline-flex items-center gap-1 font-medium underline underline-offset-4"
          state={{ question: inputText || lastQuestion }} to={`/projects/${alternative.project_id}/chat`}>
          切换到{alternative.name}（{alternative.stats?.document_count} 份文档）<ArrowRight className="size-3" />
        </Link>}
        <Link className="underline underline-offset-4" to={`/projects/${project}/documents`}>添加资料</Link>
      </div>}
      <div ref={messagesContainerRef} className="min-h-0 flex-1 overflow-y-auto px-4 sm:px-6"
        onScroll={e => { const el = e.currentTarget; follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 90 }}>
        {restoring && <div role="status" className="p-6 text-center text-sm text-muted-foreground">正在恢复对话…</div>}
        {!restoring && !historyError && messages.length === 0 && <div className="mx-auto flex min-h-full max-w-2xl flex-col items-center justify-center py-8">
          <div className="mb-4 rounded-2xl border border-primary/15 bg-primary/5 p-3 text-primary"><Sparkles className="size-6" /></div>
          <h2 className="text-center font-serif text-2xl font-semibold tracking-wide">今天想探索什么？</h2>
          <p className="mt-2 text-center text-sm text-muted-foreground">{empty ? '可以先聊聊创作灵感，也可以切换项目查看资料。' : '从项目里查找线索、对比资料，或把想法变成画面。'}</p>
          <div className="mt-7 flex flex-wrap justify-center gap-2">
            {suggestions.map(({ label, question, icon: Icon, value }) => <button key={label}
              className="flex items-center gap-2 rounded-full border bg-card px-4 py-2.5 text-sm shadow-sm transition-colors hover:border-primary/40 hover:text-primary"
              onClick={() => { setMode(value); setInputText(question.replace('这个项目主题', name)); inputRef.current?.focus() }}>
              <Icon className="size-4 text-[hsl(var(--jade))]" />{label}
            </button>)}
          </div>
        </div>}
        <div className="mx-auto max-w-3xl space-y-7">
        {messages.map((message, index) => (
          <div key={message.id} className={cn('flex gap-3 first:pt-6 last:pb-5', message.role === 'user' && 'justify-end')}>
            {message.role !== 'user' && <div className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-xl bg-[hsl(var(--jade)/.12)] text-[hsl(var(--jade-dark))] dark:text-[hsl(var(--jade-light))]">
              <Sparkles className="size-4" />
            </div>}
            <div className={cn('min-w-0', message.role === 'user' ? 'max-w-[85%]' : 'flex-1')}>
              <div className={cn('min-w-0 break-words',
                message.role === 'user' && 'rounded-2xl rounded-tr-md bg-primary/10 px-4 py-3',
                message.role === 'system' && 'text-destructive'
              )}>
                {message.role === 'assistant' && <div className="mb-2 flex min-h-7 flex-wrap items-center gap-2 text-xs text-muted-foreground">
                  <span className="text-sm font-medium text-foreground">项目助手</span>
                  {loading && index === messages.length - 1 && !message.content && !message.draft
                    ? <span role="status" className="inline-flex items-center gap-1.5"><LoaderCircle className="size-3.5 animate-spin" />{message.step || '正在连接'}</span>
                    : message.source && <span>{message.source !== 'project' && (message.mode === 'agent' || message.mode === 'image') ? '通用知识 · ' : ''}{sourceLabel[message.source]}</span>}
                </div>}
                  {message.draft && !(loading && index === messages.length - 1) && <Artwork project={project} draft={message.draft}
                    generated={message.generated}
                    previous={message.parent ?? messages.slice(0, index).reverse().find(m => m.generated)?.draft?.draft}
                    editing={!!message.parent}
                    onChange={fields => editDraft(message, fields)}
                    onComplete={prompt => setMessages(prev => prev.map(m => m.id === message.id && m.draft
                      ? { ...m, draft: { ...m.draft, prompt }, generated: true } : m))}
                    onEdit={() => { setMode('image'); setParent(message.draft?.draft); setInputText('基于所选作品修改：'); inputRef.current?.focus() }} />}
                  {message.content && (
                    message.role === 'assistant' ? (
                      (() => {
                        const reasoning = splitReasoning(message.content, loading && message.id === messages[messages.length - 1]?.id)
                        const inlineBlocks = parseInlineMultimodalBlocks(reasoning.answer)
                        return (
                          <div className="space-y-3">
                            {reasoning.isThinking && <span className="text-sm text-muted-foreground">正在整理回答…</span>}
                            {inlineBlocks.map((block, blockIndex) => (
                              block.type === 'text' ? (
                                <div
                                  key={`text-${message.id}-${blockIndex}`}
                                  className="prose prose-sm dark:prose-invert max-w-none text-sm leading-relaxed prose-p:my-2 prose-headings:my-3 prose-ul:my-2 prose-ol:my-2 prose-li:my-0.5 prose-pre:my-2 prose-code:text-[hsl(var(--vermillion))] prose-code:bg-[hsl(var(--muted))] prose-code:px-1 prose-code:py-0.5 prose-code:rounded prose-code:before:content-none prose-code:after:content-none"
                                >
                                  <ChatMarkdown>
                                    {block.content}
                                  </ChatMarkdown>
                                </div>
                              ) : (
                                <div key={`mm-${message.id}-${blockIndex}`} className="space-y-2">
                                  {renderMultimodalItems(
                                    enrichMultimodalItems(block.items, message.multimodal),
                                    `${message.id}-inline-${blockIndex}`
                                  )}
                                </div>
                              )
                            ))}
                          </div>
                        )
                      })()
                    ) : (
                      <div className="whitespace-pre-wrap text-sm leading-relaxed">
                        {message.content}
                      </div>
                    )
                  )}

                  {/* 多模态内容展示 (fallback when inline blocks don't have renderable content) */}
                  {!message.draft && !hasRenderableInlineMultimodal(message.content, message.multimodal) &&
                    message.multimodal &&
                    message.multimodal.length > 0 && (
                      <div className="mt-3">
                        <details><summary className="cursor-pointer text-xs text-muted-foreground">
                          <ImageIcon className="mr-1 inline size-3 text-[hsl(var(--jade))]" />
                          <span>查看相关素材（{message.multimodal.length}）</span></summary>
                        {renderMultimodalItems(message.multimodal, `${message.id}-fallback`)}</details>
                      </div>
                    )}

                  {message.role === 'assistant' && message.retrievalData && message.source !== 'miss' && (
                    <div className="mt-3">
                      <button type="button" aria-expanded={!!retrievalOpen[message.id]}
                        className="flex max-w-full flex-wrap items-center gap-2 rounded-lg border bg-card px-3 py-2 text-xs text-muted-foreground hover:border-primary/40"
                        onClick={() => setRetrievalOpen(prev => ({ ...prev, [message.id]: !prev[message.id] }))}>
                        <Library className="size-4 text-jade-dark" />
                        <span>项目依据</span>
                        <span>{message.retrievalData.data.entities.length} 实体 · {message.retrievalData.data.relationships.length} 关系 · {message.retrievalData.data.chunks.length} 片段</span>
                        <ChevronDown className={cn('size-3.5', retrievalOpen[message.id] && 'rotate-180')} />
                      </button>
                      {retrievalOpen[message.id] && (
                        <div className="mt-3 rounded-xl border border-[hsl(var(--border))] bg-[hsl(var(--background))] p-3">
                          {message.retrievalData && (
                            <Tabs defaultValue={message.retrievalData.data.chunks.length ? 'chunks' : 'entities'} className="w-full">
                              <TabsList className="w-full justify-start bg-transparent p-0">
                                <TabsTrigger value="entities" className="text-xs">
                                  实体
                                </TabsTrigger>
                                <TabsTrigger value="relations" className="text-xs">
                                  关系
                                </TabsTrigger>
                                <TabsTrigger value="chunks" className="text-xs">
                                  片段
                                </TabsTrigger>
                              </TabsList>

                              <TabsContent value="entities" className="mt-3">
                                <div className="max-h-56 space-y-2 overflow-y-auto pr-1">
                                  {message.retrievalData.data.entities.map((item, index) => (
                                    <div key={`ent-${index}`} className="rounded-lg border border-[hsl(var(--border))] bg-card p-2">
                                      <div className="flex items-center gap-2">
                                        <span className="text-xs font-semibold text-foreground">{item.entity_name}</span>
                                        <Badge className="text-[10px]" variant="secondary">
                                          {item.entity_type}
                                        </Badge>
                                      </div>
                                      {item.description && (
                                        <p className="mt-1 max-h-16 overflow-hidden text-xs text-muted-foreground">
                                          {item.description}
                                        </p>
                                      )}
                                      {item.file_path && (
                                        <p className="mt-1 text-[10px] text-muted-foreground truncate">
                                          {item.file_path}
                                        </p>
                                      )}
                                    </div>
                                  ))}
                                </div>
                              </TabsContent>

                              <TabsContent value="relations" className="mt-3">
                                <div className="max-h-56 space-y-2 overflow-y-auto pr-1">
                                  {message.retrievalData.data.relationships.map((item, index) => (
                                    <div key={`rel-${index}`} className="rounded-lg border border-[hsl(var(--border))] bg-card p-2">
                                      <div className="text-xs font-semibold text-foreground">
                                        {item.src_id} → {item.tgt_id}
                                      </div>
                                      {item.description && (
                                        <p className="mt-1 max-h-16 overflow-hidden text-xs text-muted-foreground">
                                          {item.description}
                                        </p>
                                      )}
                                      {item.file_path && (
                                        <p className="mt-1 text-[10px] text-muted-foreground truncate">
                                          {item.file_path}
                                        </p>
                                      )}
                                    </div>
                                  ))}
                                </div>
                              </TabsContent>

                              <TabsContent value="chunks" className="mt-3">
                                <div className="max-h-56 space-y-2 overflow-y-auto pr-1">
                                  {message.retrievalData.data.chunks.map((item, index) => (
                                    <div key={`chk-${index}`} className="rounded-lg border border-[hsl(var(--border))] bg-card p-2">
                                      <div className="flex items-center gap-2 text-[10px] text-muted-foreground">
                                        <span className="font-medium text-foreground">[{item.reference_id || '-'}]</span>
                                        {item.is_multimodal && (
                                          <Badge className="text-[10px]" variant="secondary">
                                            {item.modal_type || 'multimodal'}
                                          </Badge>
                                        )}
                                        {item.chunk_id && (
                                          <span className="truncate">{item.chunk_id}</span>
                                        )}
                                      </div>
                                      {item.content && (
                                        <p className="mt-1 max-h-20 overflow-hidden text-xs text-muted-foreground">
                                          {item.content}
                                        </p>
                                      )}
                                      {item.file_path && (
                                        <p className="mt-1 text-[10px] text-muted-foreground truncate">
                                          {item.file_path}
                                        </p>
                                      )}
                                    </div>
                                  ))}
                                </div>
                              </TabsContent>
                            </Tabs>
                          )}
                        </div>
                      )}
                    </div>
                  )}

              </div>
              <div className={cn('mt-1.5 text-[11px] text-muted-foreground', message.role === 'user' && 'text-right')}>
                {message.timestamp.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })}
              </div>
            </div>
          </div>
        ))}
        </div>
      </div>

      <div className="px-3 pb-11 pt-2 sm:px-6 lg:pb-4">
        <div className="mx-auto max-w-3xl rounded-2xl border bg-card p-2 shadow-[0_4px_18px_rgba(54,42,26,.06)] transition-colors focus-within:border-primary/50">
          {parent && <button className="mx-2 mb-1 flex items-center gap-1 rounded-md bg-muted px-2 py-1 text-xs" onClick={() => setParent(undefined)}>参考所选作品<X className="size-3" /></button>}
          <textarea ref={inputRef} value={inputText} maxLength={8000} rows={2} aria-label="输入问题或创作要求"
            placeholder={mode === 'image' ? '描述想要的画面、材质和风格…' : '输入问题，或描述你想创作的内容…'}
            onChange={e => setInputText(e.target.value)} onKeyDown={handleKeyPress}
            className="block max-h-36 min-h-14 w-full resize-none bg-transparent px-3 py-2 text-sm leading-6 outline-none [field-sizing:content]" />
          <div className="flex items-center gap-1">
            <Popover open={menu} onOpenChange={setMenu}>
              <PopoverTrigger asChild>
                <Button variant="ghost" size="sm" disabled={loading} className="rounded-xl bg-primary/5 text-primary hover:bg-primary/10 hover:text-primary">
                  <ModeIcon />{selectedMode.label}<ChevronDown />
                </Button>
              </PopoverTrigger>
              <PopoverContent side="top" align="start" avoidCollisions collisionPadding={10} className="max-h-[var(--radix-popover-content-available-height)] w-64 overflow-y-auto rounded-xl p-1.5">
                {modes.map(({ value, label, description, icon: Icon }) =>
                  <button key={value} type="button" aria-pressed={mode === value}
                    className="flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left hover:bg-muted"
                    onClick={() => { setMode(value); setMenu(false); setParent(undefined) }}>
                    <Icon className="size-4 text-primary" />
                    <div className="flex-1"><div className="text-sm font-medium">{label}</div><div className="text-xs text-muted-foreground">{description}</div></div>
                    {mode === value && <Check className="size-4 text-primary" />}
                  </button>)}
              </PopoverContent>
            </Popover>
            <label className="relative flex items-center gap-1.5 rounded-lg px-2 py-2 text-xs text-muted-foreground hover:bg-muted focus-within:ring-2 focus-within:ring-primary">
              <SlidersHorizontal className="size-4" />
              <span className="hidden sm:inline">{retrieval ? retrievalNames[retrieval] : '自动检索'}</span>
              <select aria-label="高级检索方式" value={retrieval} disabled={loading}
                className="absolute inset-0 w-full cursor-pointer opacity-0"
                onChange={e => setRetrieval(e.target.value as QueryMode | '')}>
                <option value="">自动检索</option>
                {Object.entries(retrievalNames).map(([k,v]) => <option key={k} value={k}>{v}</option>)}
              </select>
            </label>
            <span className="ml-auto hidden text-xs text-muted-foreground md:block">Enter 发送 · Shift + Enter 换行</span>
            <button type="button" aria-label={loading ? '停止回答' : '发送'} title={loading ? '停止回答' : '发送'}
              onClick={() => loading ? abortControllerRef.current?.abort() : handleSend()}
              disabled={restoring || historyError || (!loading && !inputText.trim())}
              className="ml-auto flex size-10 shrink-0 items-center justify-center rounded-xl bg-primary text-white transition-colors hover:bg-primary/90 disabled:bg-muted disabled:text-muted-foreground md:ml-2">
              {loading ? <Square className="size-4 fill-current" /> : <ArrowUp className="size-5" />}
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
