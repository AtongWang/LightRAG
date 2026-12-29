import { useState } from 'react'
import { Check, History, Pencil, Trash2, X } from 'lucide-react'
import Button from '@/components/ui/Button'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import type { ChatSession } from './agentStream'

interface Props {
  sessions: ChatSession[]
  active?: string
  disabled: boolean
  refresh: () => void
  select: (id: string) => void
  rename: (id: string, title: string) => Promise<void>
  remove: (id: string) => Promise<void>
}

export function SessionMenu({ sessions, active, disabled, refresh, select, rename, remove }: Props) {
  const [open, setOpen] = useState(false)
  const [edit, setEdit] = useState<{ id: string; title: string; deleting: boolean }>()
  const [busy, setBusy] = useState(false)
  const submit = async () => {
    if (!edit || busy) return
    setBusy(true)
    try {
      if (edit.deleting) await remove(edit.id)
      else await rename(edit.id, edit.title.trim())
      setEdit(undefined)
    } finally {
      setBusy(false)
    }
  }
  return <Popover open={open} onOpenChange={value => { setOpen(value); setEdit(undefined); if (value) refresh() }}>
    <PopoverTrigger asChild>
      <Button size="sm" variant="ghost" disabled={disabled} aria-label="历史对话">
        <History /><span className="hidden sm:inline">历史对话</span>
      </Button>
    </PopoverTrigger>
    <PopoverContent align="end" avoidCollisions collisionPadding={10}
      className="max-h-[min(28rem,var(--radix-popover-content-available-height))] w-[min(22rem,90vw)] overflow-y-auto rounded-xl p-2">
      <p className="px-3 py-2 text-xs text-muted-foreground">{sessions[0]?.shared ? '项目共享对话' : '项目对话'} · {sessions.length}</p>
      {!sessions.length && <p className="p-4 text-center text-sm text-muted-foreground">发送第一条消息后自动保存</p>}
      {sessions.map(session => edit?.id === session.id
        ? <form key={session.id} className="flex items-center gap-1 rounded-lg bg-muted p-2 text-sm"
            onSubmit={e => { e.preventDefault(); void submit() }}>
            {edit.deleting
              ? <div className="flex-1">删除这段对话？<p className="text-xs text-muted-foreground">操作不可撤销，已生成作品文件将保留。</p></div>
              : <input autoFocus aria-label="对话标题" className="min-w-0 flex-1 rounded border bg-background p-2"
                  maxLength={100} value={edit.title} onChange={e => setEdit({ ...edit, title: e.target.value })} />}
            <Button size="sm" type="submit" disabled={busy || !edit.title.trim()} aria-label={edit.deleting ? '确认删除' : '保存标题'}>
              {edit.deleting ? '删除' : <Check />}
            </Button>
            <Button variant="ghost" size="sm" type="button" disabled={busy} aria-label="取消" onClick={() => setEdit(undefined)}><X /></Button>
          </form>
        : <div key={session.id} className={`flex items-center rounded-lg px-1 hover:bg-muted ${active === session.id ? 'bg-primary/5 text-primary' : ''}`}>
            <button className="min-w-0 flex-1 px-2 py-2 text-left" disabled={busy}
              onClick={() => { setOpen(false); setEdit(undefined); select(session.id) }}>
              <span className="block truncate text-sm">{session.title}</span>
              <span className="text-xs text-muted-foreground">{new Date(session.updated_at).toLocaleString('zh-CN')}</span>
            </button>
            {session.can_manage ? <>
              <Button size="sm" variant="ghost" disabled={busy} aria-label="重命名对话" onClick={() => setEdit({ ...session, deleting: false })}><Pencil /></Button>
              <Button size="sm" variant="ghost" disabled={busy} aria-label="删除对话" onClick={() => setEdit({ ...session, deleting: true })}><Trash2 /></Button>
            </> : <span className="px-2 text-xs text-muted-foreground">可续聊</span>}
          </div>)}
    </PopoverContent>
  </Popover>
}
