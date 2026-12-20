import type { AgentEvent } from './agentStream'

export type Evidence = Extract<AgentEvent, { data: unknown }>

let database: Promise<IDBDatabase> | undefined

function openCache() {
  return database ??= new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open('project-chat-evidence', 1)
    request.onupgradeneeded = () => request.result.createObjectStore('messages')
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error)
  })
}

// Only used to migrate messages saved by the previous browser-only chat.
export async function restoreEvidence(scope: string, ids: string[]) {
  const db = await openCache()
  const store = db.transaction('messages').objectStore('messages')
  const found = new Map<string, Evidence>()
  await Promise.all(ids.map(id => new Promise<void>((resolve, reject) => {
    const request = store.get([scope, id])
    request.onsuccess = () => {
      if (request.result) found.set(id, request.result)
      resolve()
    }
    request.onerror = () => reject(request.error)
  })))
  return found
}
