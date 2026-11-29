#!/usr/bin/env node
/**
 * verify_tokens.mjs · 校验所有 var(--vkb-*) / var(--z-*) 引用均有定义（DESIGN.md v2.3 §15-A2）
 * 用法：npm run verify:tokens
 * 逻辑：收集 tokens.css 的变量定义集 → 扫 src/**\/*.{vue,css,ts} 的变量引用 → 输出缺失清单
 */
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = join(dirname(fileURLToPath(import.meta.url)), '..', 'src')
const tokensPath = join(root, 'styles', 'tokens.css')

// ---- 1. 收集定义集（tokens.css） ----
const tokensText = readFileSync(tokensPath, 'utf-8')
const defined = new Set()
for (const m of tokensText.matchAll(/^\s*(--(?:vkb|z|el)-[a-z0-9-]+)\s*:/gm)) defined.add(m[1])

// ---- 2. 收集引用集（src 下 .vue/.css/.ts；跳过 tokens.css 自身与 styles 外注释无碍——引用即需定义） ----
const SKIP_DIRS = new Set(['node_modules', 'dist', '.git'])
const refs = new Map() // name -> [file:line]
function walk(dir) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name)
    if (statSync(p).isDirectory()) {
      if (SKIP_DIRS.has(name)) continue
      walk(p)
      continue
    }
    if (!/\.(vue|css|ts)$/.test(name)) continue
    if (p === tokensPath) continue // tokens.css 自身是定义处，不查引用
    const text = readFileSync(p, 'utf-8')
    const lines = text.split('\n')
    lines.forEach((line, i) => {
      for (const m of line.matchAll(/var\(\s*(--(?:vkb|z)-[a-z0-9-]+)/g)) {
        const list = refs.get(m[1]) || []
        list.push(`${p}:${i + 1}`)
        refs.set(m[1], list)
      }
    })
  }
}
walk(root)

// ---- 3. 比对输出 ----
const missing = [...refs.keys()].filter((n) => !defined.has(n))
if (missing.length) {
  console.error(`verify:tokens 失败 —— ${missing.length} 个变量被引用但未在 tokens.css 定义：\n`)
  for (const name of missing) {
    console.error(`  ${name}`)
    for (const loc of refs.get(name).slice(0, 3)) console.error(`    ${loc}`)
  }
  process.exit(1)
}
console.log(`verify:tokens 通过 —— ${refs.size} 个变量引用全部有定义`)
