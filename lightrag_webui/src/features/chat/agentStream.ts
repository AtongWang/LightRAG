import type { QueryDataResponse } from '@/api/lightrag'
import type { MultimodalQueryResult } from '@/types/multimodal'

export type Draft = {
  draft: string
  prompt: string
  assets: string[]
  prompt_assets?: string[]
  selected?: string[]
  reuse?: boolean
}
export type Source = 'empty' | 'direct' | 'miss' | 'project'
export type ChatSession = { id: string; title: string; updated_at: string; shared: boolean; can_manage: boolean }
export type StoredTurn = {
  id: string
  question: string
  timestamp: string
  mode: 'agent' | 'ask' | 'research' | 'image'
  parent?: string
  text?: string
  source?: Source
  interrupted?: boolean
  draft?: Draft
  generated?: boolean
  data?: QueryDataResponse['data']
  media?: MultimodalQueryResult[]
}

export type AgentEvent =
  | { session: ChatSession; turn_id: string }
  | { source: Source }
  | { step: string }
  | { text: string }
  | { data: QueryDataResponse['data']; media: MultimodalQueryResult[] }
  | Draft

export async function readAgentStream(stream: ReadableStream<Uint8Array>, onEvent: (event: AgentEvent) => void) {
  const reader = stream.getReader()
  const decoder = new TextDecoder()
  let pending = ''
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) throw new Error('任务连接已中断')
      const lines = (pending + decoder.decode(value, { stream: true })).split('\n')
      pending = lines.pop() ?? ''
      for (const line of lines) {
        if (!line.trim()) continue
        const event = JSON.parse(line)
        if (event.error) throw new Error(event.error)
        if (event.done) return
        onEvent(event)
      }
    }
  } finally {
    await reader.cancel().catch(() => {})
  }
}
