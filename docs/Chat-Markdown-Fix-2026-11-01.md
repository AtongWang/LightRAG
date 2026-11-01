# Chinese Markdown emphasis rendering

The answer `**壁画讲述的故事大意是：**舍卫国王` reproduced a CommonMark
delimiter ambiguity: punctuation before the closing marker and adjacent Chinese
text prevented the intended strong span from closing. Later markers could then
bold the wrong passage.

The shared [ChatMarkdown](../lightrag_webui/src/features/chat/ChatMarkdown.tsx)
renderer now uses `remark-cjk-friendly/parseOnly` for both answers and reasoning.
This handles the delimiter rules during parsing instead of rewriting stored
answers or enabling raw HTML.

Validation: 18 Bun tests passed, targeted ESLint passed, and Vite production build
passed. Regression coverage includes Chinese punctuation, nested links/code,
escaped asterisks, unfinished streaming markers, tables, math, and unsafe HTML.
Browser visual verification remains pending. Hard-refresh the browser to load
the rebuilt frontend.
