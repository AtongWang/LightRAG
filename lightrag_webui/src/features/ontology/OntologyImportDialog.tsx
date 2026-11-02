/**
 * Ontology Import Dialog Component
 * Dialog for importing ontology with templates and JSON input
 */

import { useState } from 'react'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogFooter,
} from '@/components/ui/Dialog'
import Button from '@/components/ui/Button'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/Tabs'
import { Download, Upload, FileText, Copy, Check } from 'lucide-react'

interface OntologyImportDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  onImport: (jsonData: string) => Promise<void>
  isImporting: boolean
}

// Demo templates
const DEMO_TEMPLATES = [
  {
    id: 'general',
    name: '文化遗产基因表达通用语义模型',
    description: '文化遗产基因表达本体（简化示例）',
    entityCount: 65,
    relationCount: 36,
    data: {
      name: '文化遗产基因表达通用语义模型',
      description: '文化遗产基因表达本体（简化示例）',
      language: 'zh',
      entity_types: ['文化遗产', '文化基因', '表达载体', '传承人', '地点', '其他'],
      relation_types: ['表达', '传承', '包含', '位于', '其他']
    }
  },
  {
    id: 'academic',
    name: 'CIDOC CRM',
    description: '文化遗产信息本体（简化示例）',
    entityCount: 89,
    relationCount: 151,
    data: {
      name: 'CIDOC CRM',
      description: '文化遗产信息本体（简化示例）',
      language: 'zh',
      entity_types: ['人物', '物件', '地点', '事件', '时间跨度', '其他'],
      relation_types: ['参与', '位于', '发生于', '包含', '其他']
    }
  },
  {
    id: 'business',
    name: '可移动文物通用语义模型',
    description: '可移动文物本体（简化示例）',
    entityCount: 129,
    relationCount: 297,
    data: {
      name: '可移动文物通用语义模型',
      description: '可移动文物本体（简化示例）',
      language: 'zh',
      entity_types: ['可移动文物', '材质', '工艺', '年代', '收藏机构', '其他'],
      relation_types: ['采用材质', '采用工艺', '制作于', '收藏于', '其他']
    }
  },
  {
    id: 'medical',
    name: '不可移动文物通用语义模型',
    description: '不可移动文物本体（简化示例）',
    entityCount: 111,
    relationCount: 89,
    data: {
      name: '不可移动文物通用语义模型',
      description: '不可移动文物本体（简化示例）',
      language: 'zh',
      entity_types: ['不可移动文物', '遗址', '建筑', '地点', '年代', '其他'],
      relation_types: ['位于', '建造于', '包含', '保护', '其他']
    }
  }
]

export function OntologyImportDialog({
  open,
  onOpenChange,
  onImport,
  isImporting
}: OntologyImportDialogProps) {
  const [jsonInput, setJsonInput] = useState('')
  const [activeTab, setActiveTab] = useState<'templates' | 'input'>('templates')
  const [copiedId, setCopiedId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const handleDownloadTemplate = (template: typeof DEMO_TEMPLATES[0]) => {
    const dataStr = JSON.stringify(template.data, null, 2)
    const dataBlob = new Blob([dataStr], { type: 'application/json' })
    const url = URL.createObjectURL(dataBlob)
    const link = document.createElement('a')
    link.href = url
    link.download = `ontology-template-${template.id}.json`
    link.click()
    URL.revokeObjectURL(url)
  }

  const handleCopyTemplate = async (template: typeof DEMO_TEMPLATES[0]) => {
    const dataStr = JSON.stringify(template.data, null, 2)
    await navigator.clipboard.writeText(dataStr)
    setCopiedId(template.id)
    setTimeout(() => setCopiedId(null), 2000)
  }

  const handleUseTemplate = (template: typeof DEMO_TEMPLATES[0]) => {
    setJsonInput(JSON.stringify(template.data, null, 2))
    setActiveTab('input')
    setError(null)
  }

  const handleFileUpload = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    if (!file) return

    try {
      const text = await file.text()
      // Validate JSON
      JSON.parse(text)
      setJsonInput(text)
      setError(null)
    } catch (e) {
      setError('文件格式错误，请确保是有效的JSON文件')
    }
    // Reset file input
    event.target.value = ''
  }

  const handleImport = async () => {
    if (!jsonInput.trim()) {
      setError('请输入或上传本体JSON')
      return
    }

    try {
      // Validate JSON
      JSON.parse(jsonInput)
      setError(null)
      await onImport(jsonInput)
      // Reset state after successful import
      setJsonInput('')
      setActiveTab('templates')
      onOpenChange(false)
    } catch (e) {
      if (e instanceof SyntaxError) {
        setError('JSON格式错误，请检查输入')
      } else {
        setError(e instanceof Error ? e.message : '导入失败')
      }
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-3xl max-h-[85vh] overflow-hidden flex flex-col">
        <DialogHeader>
          <DialogTitle>导入本体</DialogTitle>
          <DialogDescription>
            选择模板快速开始，或上传/粘贴自定义本体JSON
          </DialogDescription>
        </DialogHeader>

        <Tabs value={activeTab} onValueChange={(v) => setActiveTab(v as 'templates' | 'input')} className="flex-1 overflow-hidden flex flex-col">
          <TabsList className="grid w-full grid-cols-2">
            <TabsTrigger value="templates">
              <FileText className="w-4 h-4 mr-2" />
              模板库
            </TabsTrigger>
            <TabsTrigger value="input">
              <Upload className="w-4 h-4 mr-2" />
              上传/粘贴
            </TabsTrigger>
          </TabsList>

          <TabsContent value="templates" className="flex-1 overflow-auto mt-4">
            <div className="grid grid-cols-2 gap-4">
              {DEMO_TEMPLATES.map((template) => (
                <div
                  key={template.id}
                  className="border rounded-lg p-4 hover:border-primary transition-colors"
                >
                  <div className="flex items-start justify-between">
                    <div>
                      <h4 className="font-semibold">{template.name}</h4>
                      <div className="flex gap-2 mt-2 text-xs text-muted-foreground">
                        <span>{template.entityCount} 实体</span>
                        <span>•</span>
                        <span>{template.relationCount} 关系</span>
                      </div>
                    </div>
                  </div>
                  <div className="flex gap-2 mt-3">
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => handleDownloadTemplate(template)}
                    >
                      <Download className="w-3 h-3 mr-1" />
                      下载
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => handleCopyTemplate(template)}
                    >
                      {copiedId === template.id ? (
                        <>
                          <Check className="w-3 h-3 mr-1" />
                          已复制
                        </>
                      ) : (
                        <>
                          <Copy className="w-3 h-3 mr-1" />
                          复制
                        </>
                      )}
                    </Button>
                    <Button
                      size="sm"
                      onClick={() => handleUseTemplate(template)}
                    >
                      使用
                    </Button>
                  </div>
                </div>
              ))}
            </div>
          </TabsContent>

          <TabsContent value="input" className="flex-1 overflow-hidden flex flex-col mt-4">
            <div className="flex-1 flex flex-col gap-4 min-h-0">
              <div className="flex gap-2">
                <label className="flex-1">
                  <input
                    type="file"
                    accept=".json"
                    onChange={handleFileUpload}
                    className="hidden"
                  />
                  <Button variant="outline" className="w-full" asChild>
                    <span>
                      <Upload className="w-4 h-4 mr-2" />
                      上传JSON文件
                    </span>
                  </Button>
                </label>
              </div>
              
              <div className="flex-1 min-h-0">
                <textarea
                  className="w-full h-full min-h-[300px] p-3 border rounded-lg font-mono text-sm resize-none focus:outline-none focus:ring-2 focus:ring-primary"
                  placeholder={`粘贴本体JSON，格式示例：
{
  "name": "本体名称",
  "description": "描述",
  "language": "zh",
  "entity_types": ["Person", "Location", "Other"],
  "relation_types": ["关联", "Other"]
}`}
                  value={jsonInput}
                  onChange={(e) => {
                    setJsonInput(e.target.value)
                    setError(null)
                  }}
                />
              </div>

              {error && (
                <div className="text-sm text-destructive">{error}</div>
              )}
            </div>
          </TabsContent>
        </Tabs>

        <DialogFooter className="mt-4">
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button 
            onClick={handleImport} 
            disabled={isImporting || !jsonInput.trim()}
          >
            {isImporting ? '导入中...' : '确认导入'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
