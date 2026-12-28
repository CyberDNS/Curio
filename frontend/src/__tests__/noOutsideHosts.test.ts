import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, extname } from 'node:path'
import { describe, expect, it } from 'vitest'

// Curio serves everything the browser needs itself: no font, script or
// stylesheet may be loaded from another host.
const root = process.cwd()
const OUTSIDE = String.raw`(?:https?:)?//(?!localhost\b|127\.0\.0\.1)[a-z0-9-]+\.[a-z0-9.-]+`

const patterns: RegExp[] = [
  new RegExp(String.raw`<(?:link|script)\b[^>]*\b(?:href|src)\s*=\s*["']${OUTSIDE}`, 'gi'),
  new RegExp(String.raw`@import\s+(?:url\(\s*)?["']?${OUTSIDE}`, 'gi'),
  new RegExp(String.raw`url\(\s*["']?${OUTSIDE}`, 'gi'),
]

function walk(dir: string, exts: string[], out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) {
      if (name === '__tests__' || name === 'test') continue
      walk(path, exts, out)
    } else if (exts.includes(extname(name))) out.push(path)
  }
  return out
}

function offenders(text: string): string[] {
  return patterns.flatMap((re) => text.match(re) ?? [])
}

describe('no outside hosts', () => {
  it('index.html and stylesheets load nothing from another host', () => {
    const files = [join(root, 'index.html'), ...walk(join(root, 'src'), ['.css'])]
    const found = files.flatMap((f) => offenders(readFileSync(f, 'utf8')).map((o) => `${f}: ${o}`))
    expect(found).toEqual([])
  })

  it('the detector catches the old Google Fonts lines', () => {
    expect(offenders('<link rel="preconnect" href="https://fonts.googleapis.com" />')).not.toEqual([])
    expect(offenders('<link href="https://fonts.googleapis.com/css2?family=Inter" rel="stylesheet" />')).not.toEqual([])
    expect(offenders('@import url("https://fonts.googleapis.com/css2");')).not.toEqual([])
    expect(offenders('@font-face{src:url(https://fonts.gstatic.com/a.woff2)}')).not.toEqual([])
    expect(offenders('<a href="https://example.com/article">x</a>')).toEqual([])
  })
})
