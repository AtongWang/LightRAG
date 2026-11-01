import { expect, test } from 'bun:test'
import { renderToStaticMarkup } from 'react-dom/server'
import { ChatMarkdown } from './ChatMarkdown'

test('renders Chinese bold ending in punctuation next to Chinese text', () => {
  const html = renderToStaticMarkup(<ChatMarkdown>{'**壁画讲述的故事大意是：**舍卫国王。这里是**“风树之斗”**的描述。'}</ChatMarkdown>)
  expect(html).toContain('<strong>壁画讲述的故事大意是：</strong>舍卫国王')
  expect(html).toContain('<strong>“风树之斗”</strong>的描述')
})

test('preserves code, escaped asterisks and unfinished streaming bold', () => {
  const html = renderToStaticMarkup(<ChatMarkdown>{'`**代码：**正文`\n\n```text\n**代码：**正文\n```\n\n\\*\\*字面量：\\*\\*正文\n\n**尚未结束'}</ChatMarkdown>)
  expect(html).toContain('<code>**代码：**正文</code>')
  expect(html).toContain('**代码：**正文\n</code></pre>')
  expect(html).toContain('**字面量：**正文')
  expect(html).toContain('**尚未结束')
  expect(html).not.toContain('<strong>')
})

test('renders nested formatting and links inside Chinese bold', () => {
  const html = renderToStaticMarkup(<ChatMarkdown>{'**“[壁画](https://example.com)与`题记`”：**正文，**普通加粗**。'}</ChatMarkdown>)
  expect(html).toContain('<strong>“<a ')
  expect(html).toContain('<code>题记</code>”：</strong>正文')
  expect(html).toContain('<strong>普通加粗</strong>')
})

test('renders headings, lists, tables, inline code, code blocks and math', () => {
  const html = renderToStaticMarkup(<ChatMarkdown>{'# 标题\n\n- 项目\n\n| 名称 |\n| --- |\n| 文物 |\n\n`inline`\n\n```python\nprint(1)\n```\n\n$x^2$'}</ChatMarkdown>)
  for (const tag of ['<h1>', '<ul>', '<table>', '<code>', '<pre>', 'katex']) expect(html).toContain(tag)
  expect(html).not.toContain('<pre><div')
})

test('keeps unsafe HTML inactive and external links isolated', () => {
  const html = renderToStaticMarkup(<ChatMarkdown>{'<script>alert(1)</script>\n\n[来源](https://example.com)'}</ChatMarkdown>)
  expect(html).not.toContain('<script>')
  expect(html).toContain('rel="noopener noreferrer"')
})
