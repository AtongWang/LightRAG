import { useEffect, useState } from 'react'
import { Check, ChevronDown, Download, ImagePlus, LoaderCircle, PencilLine } from 'lucide-react'
import Button from '@/components/ui/Button'
import { MultimodalImage } from '@/components/multimodal'
import { artworkReferences, generateArtwork, loadArtwork } from '@/api/lightrag'
import type { Draft } from './agentStream'

function ReferenceImage({ project, id, asset }: { project: string; id: string; asset?: string }) {
  const [image, setImage] = useState<{ url: string; type: string }>()
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let active = true
    let url = ''
    loadArtwork(project, id, asset).then(blob => {
      if (!active) return
      url = URL.createObjectURL(blob)
      setImage({ url, type: blob.type.split('/')[1] })
    }).catch(() => { if (active) setFailed(true) })
    return () => { active = false; if (url) URL.revokeObjectURL(url) }
  }, [project, id, asset])
  if (!image) return <span className="grid size-24 place-items-center rounded-lg bg-muted">{failed ? '原图不可用' : '加载中…'}</span>
  return <div className="w-24 space-y-1">
    <a href={image.url} target="_blank" rel="noreferrer" title="查看原图">
      <img className="size-24 rounded-lg border object-cover" src={image.url} alt={asset ? '项目参考图' : '上一版作品'} />
    </a>
    <a className="block text-center hover:underline" href={image.url} download={`${asset ?? id}.${image.type}`}>下载原图</a>
  </div>
}

function References({ project, id }: { project: string; id: string }) {
  const [info, setInfo] = useState<Awaited<ReturnType<typeof artworkReferences>>>()
  const descriptionOnly = info?.prompt_assets.filter(asset => !info.references.includes(asset)) ?? []
  const [open, setOpen] = useState(false)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    if (!open || info) return
    let active = true
    artworkReferences(project, id).then(result => { if (active) setInfo(result) })
      .catch(() => { if (active) setFailed(true) })
    return () => { active = false }
  }, [open, info, project, id])
  return <details className="group border-t px-4 text-xs text-muted-foreground"
    onToggle={e => setOpen(e.currentTarget.open)}>
    <summary className="flex cursor-pointer list-none items-center justify-between py-3">参考图片<ChevronDown className="size-4 group-open:rotate-180" /></summary>
    {open && <div className="space-y-3 pb-4">
      {info ? <>
        <p>{info.references.length || info.parent ? '实际用于生图的原图' : '本次生图仅发送了文字描述'}</p>
        <div className="flex flex-wrap gap-3">
          {info.parent && <ReferenceImage project={project} id={info.parent} />}
          {info.references.map(asset => <div key={asset}>
            <ReferenceImage project={project} id={id} asset={asset} />
            {info.prompt_assets.includes(asset) && <p className="mt-1 text-center text-jade-dark">也用于拟稿</p>}
          </div>)}
        </div>
        {descriptionOnly.length > 0 && <>
          <p>仅在拟稿时提供了文字描述的图片</p>
          <div className="flex flex-wrap gap-3">
            {descriptionOnly.map(asset => <ReferenceImage key={asset} project={project} id={id} asset={asset} />)}
          </div>
        </>}
      </> : failed ? '无法读取参考图片记录' : '正在读取…'}
    </div>}
  </details>
}

export function Artwork({ project, draft, generated, previous, editing, onChange, onComplete, onEdit }: {
  project: string
  draft: Draft
  generated?: boolean
  previous?: string
  editing: boolean
  onChange: (fields: Partial<Draft>) => void
  onComplete: (prompt: string) => void
  onEdit: () => void
}) {
  const { prompt, selected = [], reuse = editing } = draft
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [url, setUrl] = useState('')
  const [extension, setExtension] = useState('')

  useEffect(() => {
    if (!generated) return
    let active = true
    let local = ''
    loadArtwork(project, draft.draft).then(blob => {
      if (!active) return
      local = URL.createObjectURL(blob)
      setExtension(blob.type.split('/')[1])
      setUrl(local)
    }).catch(() => { if (active) setError('作品加载失败，请刷新重试') })
    return () => {
      active = false
      if (local) URL.revokeObjectURL(local)
    }
  }, [project, draft.draft, generated])

  const generate = async () => {
    setBusy(true)
    setError('')
    try {
      await generateArtwork(project, draft.draft, {
        prompt, references: selected, parent: reuse ? previous : undefined
      })
      onComplete(prompt)
    } catch (err) {
      setError(err instanceof Error ? err.message : '图片生成失败')
    } finally {
      setBusy(false)
    }
  }

  return <div className="mt-2 w-full max-w-xl overflow-hidden rounded-2xl border bg-card text-sm shadow-sm">
    {generated ? <>
      {url ? <a href={url} target="_blank" rel="noreferrer" title="查看原图" className="block bg-muted">
        <img src={url} alt="生成作品，点击查看原图" className="mx-auto max-h-[28rem] object-contain" />
      </a> : !error && <div className="flex h-40 items-center justify-center text-muted-foreground">正在加载作品…</div>}
      <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2.5">
        <Button size="sm" variant="ghost" className="rounded-lg" onClick={onEdit}><PencilLine />继续创作</Button>
        {url && <Button asChild size="sm" variant="outline" className="rounded-lg">
          <a href={url} download={`${draft.draft}.${extension}`}><Download />下载作品</a>
        </Button>}
      </div>
      <References project={project} id={draft.draft} />
      <details className="group border-t px-4 text-xs text-muted-foreground">
        <summary className="flex cursor-pointer list-none items-center justify-between py-3">生成提示词<ChevronDown className="size-4 group-open:rotate-180" /></summary>
        <p className="whitespace-pre-line pb-4 leading-6">{draft.prompt}</p>
      </details>
    </> : <fieldset disabled={busy} className="min-w-0 space-y-3 p-4">
      <div className="flex items-center gap-2 font-medium"><ImagePlus className="size-4 text-primary" />画面描述
        <span className="ml-auto text-xs font-normal text-muted-foreground">可直接编辑</span>
      </div>
      <textarea aria-label="图片提示词" value={prompt} maxLength={4000} rows={5}
        className="block w-full resize-y rounded-xl border bg-background p-3 leading-6 focus:outline-primary" onChange={e => onChange({ prompt: e.target.value })} />
      {previous && <label className="flex cursor-pointer items-center gap-2">
        <input className="size-4 accent-primary" type="checkbox" checked={reuse} onChange={e => onChange({ reuse: e.target.checked })} />
        {editing ? '使用所选作品作为参考' : '使用上一张生成作品作为参考'}
      </label>}
      {draft.assets.length > 0 && <>
        <div className="flex items-center justify-between">项目参考图<span className="text-xs text-muted-foreground">已选 {selected.length} / 3</span></div>
        <div className="flex gap-2 overflow-x-auto pb-2">
          {draft.assets.map((id, index) => <label key={id} className="relative size-20 shrink-0 cursor-pointer overflow-hidden rounded-xl border bg-muted has-[:checked]:border-primary">
            <MultimodalImage assetId={id} thumbnail maxHeight={80} maxWidth={80} imageClassName="size-20 object-cover" zoomable={false} />
            <input type="checkbox" className="peer absolute inset-0 size-full cursor-pointer opacity-0 disabled:cursor-not-allowed" aria-label={`参考图 ${index + 1}`} checked={selected.includes(id)}
              disabled={selected.length >= 3 && !selected.includes(id)}
              onChange={e => onChange({ selected: e.target.checked ? [...selected, id] : selected.filter(x => x !== id) })} />
            {draft.prompt_assets?.includes(id) && <span className="pointer-events-none absolute inset-x-0 bottom-0 bg-black/60 py-0.5 text-center text-[10px] text-white">拟稿描述</span>}
            <span className="pointer-events-none absolute right-1.5 top-1.5 grid size-5 place-items-center rounded-full border bg-white/90 text-transparent peer-checked:bg-primary peer-checked:text-white peer-focus-visible:ring-2 peer-focus-visible:ring-primary"><Check className="size-3.5" /></span>
          </label>)}
        </div>
      </>}
      <div className="flex flex-wrap items-center gap-3 border-t pt-3">
        <p className="min-w-40 flex-1 text-xs leading-5 text-muted-foreground">确认后将描述与所选图片发送至外部图片服务，可能产生费用。</p>
        <Button className="rounded-xl" disabled={busy || !prompt.trim()} onClick={generate}>
          {busy ? <LoaderCircle className="animate-spin" /> : <ImagePlus />}{busy ? '正在生成…' : '确认生成图片'}
        </Button>
      </div>
    </fieldset>}
    {error && <p role="alert" className="px-4 pb-3 text-destructive">{error}</p>}
  </div>
}
