import { expect, test } from 'bun:test'
import { readAgentStream, type AgentEvent } from './agentStream'

function stream(input: string) {
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (const byte of new TextEncoder().encode(input)) controller.enqueue(Uint8Array.of(byte))
      controller.close()
    }
  })
}

test('agent events survive fragmented Chinese and multiple event types', async () => {
  const events: AgentEvent[] = []
  await readAgentStream(stream('{"step":"检索"}\n{"text":"壁画"}\n{"done":true}\n'), e => events.push(e))
  expect(events).toEqual([{ step: '检索' }, { text: '壁画' }])
})

test('agent stream rejects incomplete tasks and server errors', async () => {
  await expect(readAgentStream(stream(''), () => {})).rejects.toThrow('中断')
  await expect(readAgentStream(stream('{"error":"失败"}\n'), () => {})).rejects.toThrow('失败')
})

test('keeps prompt evidence separate from candidate images', async () => {
  const draft = { draft: '1', prompt: '飞天', assets: ['wall', 'fabric'], prompt_assets: ['wall'] }
  const events: AgentEvent[] = []
  await readAgentStream(stream(JSON.stringify(draft) + '\n{"done":true}\n'), event => events.push(event))
  expect(events).toEqual([draft])
})

test('the server identifies the session and turn before streaming an answer', async () => {
  const start = { session: { id: 's', title: '画面', updated_at: '2026-12-20', shared: true, can_manage: false }, turn_id: 't' }
  const events: AgentEvent[] = []
  await readAgentStream(stream(JSON.stringify(start) + '\n{"text":"回答"}\n{"done":true}\n'), e => events.push(e))
  expect(events).toEqual([start, { text: '回答' }])
})
