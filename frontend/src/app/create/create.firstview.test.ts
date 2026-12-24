/**
 * Source-level regression tests for the /create first view.
 *
 * In December 20 people signed up, 18 verified and 1 built a site. The
 * page they landed on was seven sections long, its Generate buttons were
 * disabled with no explanation until two fields were filled, the WhatsApp
 * number was inside a collapsed card, and the text mixed two languages.
 * The first view is now three fields and one button, everything else is
 * optional and closed, and every word comes from lib/createText.ts.
 *
 * The page is too large to render in a unit test, so these read it.
 */
import { describe, it, expect } from 'vitest'
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, resolve } from 'node:path'
import ts from 'typescript'

const dir = __dirname
const src = readFileSync(resolve(dir, 'page.tsx'), 'utf-8')

function filesUnder(root: string): string[] {
  return readdirSync(root).flatMap((name) => {
    const full = join(root, name)
    if (statSync(full).isDirectory()) return filesUnder(full)
    return /\.(tsx?|css)$/.test(name) && !/\.test\.tsx?$/.test(name) ? [full] : []
  })
}

describe('/create first view', () => {
  const first = src.slice(src.indexOf('data-testid="create-first-view"'), src.indexOf('data-testid="advanced-toggle"'))

  it('asks for three things, in order, then offers one Generate button', () => {
    const name = first.indexOf('id="cr-business-name"')
    const story = first.indexOf('id="cr-description"')
    const whatsapp = first.indexOf('id="cr-whatsapp"')
    const go = first.indexOf('data-testid="generate-button"')
    expect(name).toBeGreaterThan(-1)
    expect(story).toBeGreaterThan(name)
    expect(whatsapp).toBeGreaterThan(story)
    expect(go).toBeGreaterThan(whatsapp)
    // exactly three fields the merchant must look at; the menu box is the
    // only other input and it is closed until a food shop has no menu
    const inputs = first.match(/<(input|textarea)\b/g) || []
    expect(inputs.length).toBe(4)
    expect(first).toMatch(/\{menuNudge && \([\s\S]{0,900}id="cr-menu-nudge-input"/)
  })

  it('never disables Generate for an empty field — it says what is missing instead', () => {
    expect(first).toMatch(/onClick=\{handleGenerate\} disabled=\{loading\} className="cr-gen-btn" data-testid="generate-button"/)
    expect(src).not.toMatch(/disabled=\{loading \|\| description\.length < 10/)
    const start = src.indexOf('const handleGenerate = async')
    const body = src.slice(start, src.indexOf('/api/generate/start', start))
    expect(body).toMatch(/failField\('name', tx\.needName, 'cr-business-name'\)/)
    expect(body).toMatch(/failField\('story', tx\.needStory, 'cr-description'\)/)
    expect(body).toMatch(/const problem = whatsappProblem\(whatsappNumber\)[\s\S]{0,200}failField\('whatsapp', problem === 'empty' \? tx\.needWhatsapp : tx\.badWhatsapp, 'cr-whatsapp'\)/)
    // the message is shown at the field and the field takes focus
    expect(src).toMatch(/const failField = [\s\S]{0,500}setFieldError\(\{ field, message \}\)[\s\S]{0,400}\.focus\(/)
  })

  it('shows the server\'s own message at the WhatsApp field when it asks for a contact method', () => {
    expect(src).toMatch(/errorData\.error === 'contact_method_required'[\s\S]{0,200}failField\('whatsapp', errorData\.message \|\| tx\.needWhatsapp, 'cr-whatsapp'\)/)
  })

  it('keeps everything else in advanced settings, closed until asked for', () => {
    expect(src).toMatch(/const \[advancedOpen, setAdvancedOpen\] = useState\(false\)/)
    expect(src).toMatch(/data-testid="advanced-toggle"[\s\S]{0,300}onClick=\{\(\) => setAdvancedOpen\(open => !open\)\}/)
    // unmounted, not hidden: a browser cannot autofill a field that is not there
    expect(src).toMatch(/\{advancedOpen && \(\s*<div id="cr-advanced"/)
    const advanced = src.slice(src.indexOf('<div id="cr-advanced"'))
    for (const section of ['tx.secMenuTitle', 'tx.secFeaturesTitle', 'tx.secPayTitle', 'tx.secLookTitle', 'tx.secHeroTitle']) {
      expect(advanced).toContain(section)
      expect(first).not.toContain(section)
    }
  })

  it('keeps voice input and one-tap examples, and an example only fills text', () => {
    expect(first).toContain('<VoiceStoryButton')
    expect(first).toMatch(/CREATE_EXAMPLES\[language\]\.map\(/)
    const fill = src.slice(src.indexOf('const fillExample = '), src.indexOf('const addMenuAndGenerate'))
    expect(fill).toMatch(/setBusinessName\(example\.name\)/)
    expect(fill).toMatch(/setDescription\(example\.story\)/)
    // editable text, nothing started, and the merchant's number is theirs
    expect(fill).not.toMatch(/handleGenerate|setWhatsappNumber|setLoading/)
    expect(first).not.toMatch(/readOnly/)
  })
})

describe('/create autosave', () => {
  it('restores once on load and saves a moment after each change', () => {
    expect(src).toMatch(/const d = loadCreateDraft\(\)\s*if \(!d\) return/)
    expect(src).toMatch(/const timer = setTimeout\(\(\) => \{\s*saveCreateDraft\(\{[\s\S]{0,700}\}, CREATE_DRAFT_DEBOUNCE_MS\)\s*return \(\) => clearTimeout\(timer\)/)
    // typed text wins over a stored draft that arrives a tick later
    expect(src).toMatch(/setBusinessName\(prev => prev \|\| d\.businessName\)/)
  })

  it('clears the draft on publish, on starting over and on log out — not on Generate', () => {
    const reset = src.slice(src.indexOf('const resetMerchantInputs'), src.indexOf('const draftLoaded'))
    expect(reset).toContain('clearCreateDraft()')
    expect(src).toMatch(/toast\.success\(tx\.publishDone\)[\s\S]{0,300}clearCreateDraft\(\)/)
    const logout = src.slice(src.indexOf('async function handleLogout'), src.indexOf('async function handleLogout') + 600)
    expect(logout).toContain('resetMerchantInputs()')
    const start = src.indexOf('const handleGenerate = async')
    const generate = src.slice(start, src.indexOf('const handlePublish', start))
    expect(generate).not.toContain('clearCreateDraft')
  })
})

describe('/create payment choices', () => {
  it('tells the server whether cash on delivery is the merchant\'s choice or only the default', () => {
    expect(src).toMatch(/const \[codTouched, setCodTouched\] = useState\(false\)/)
    expect(src).toMatch(/const togglePaymentMethod = \(id: 'cod' \| 'qr'\) => \{[\s\S]{0,160}if \(id === 'cod'\) setCodTouched\(true\)/)
    // both requests that carry `payment` (build and publish) carry the flag
    const sent = src.match(/payment: \{\s*cod: paymentMethods\.cod,\s*cod_explicit: codTouched,\s*qr: paymentMethods\.qr,/g) || []
    expect(sent.length).toBe(2)
    expect((src.match(/payment: \{/g) || []).length).toBe(2)
    // nothing else sets the flag to true, and starting over clears it
    expect((src.match(/setCodTouched\(true\)/g) || []).length).toBe(1)
    expect(src).toMatch(/setPaymentMethods\(\{ cod: true, qr: false \}\)\s*setCodTouched\(false\)/)
    // a restored draft brings the choice back with it
    expect(src).toMatch(/setPaymentMethods\(d\.paymentMethods\)\s*setCodTouched\(d\.codTouched\)/)
  })

  it('describes the QR option as the merchant\'s own QR, with no gateway it does not use', () => {
    expect(src).not.toMatch(/Stripe|ToyyibPay|boleh setup lepas generate/i)
  })
})

describe('/create build progress', () => {
  it('shows the server\'s progress, not an animation of its own', () => {
    expect(src).toMatch(/<BuildProgress\s+tx=\{tx\}\s+progress=\{progress\}\s+kind=\{buildKind\}\s+startedAt=\{buildStartedAt\}/)
    expect(existsSync(resolve(dir, 'components/LiveBuildStudio.tsx'))).toBe(false)
    // every write to the number comes from a status response, a reset or completion
    const writes = (src.match(/setProgress\(([^)]*)\)/g) || []).map(w => w.replace(/\s+/g, ''))
    for (const w of writes) {
      expect(['setProgress(newProgress)', 'setProgress(100)', 'setProgress(0)', "setProgress(typeofdata?.progress==='number'?data.progress:0)"]).toContain(w)
    }
    const panel = readFileSync(resolve(dir, 'components/BuildProgress.tsx'), 'utf-8')
    expect(panel).toMatch(/buildSteps\(/)
    expect(panel).not.toMatch(/Math\.random|4K|60FPS|LIVE/)
    // its one timer is the stopwatch
    expect(panel.match(/setInterval\(/g)?.length).toBe(1)
    expect(panel).toMatch(/setInterval\(\(\) => setNow\(Date\.now\(\)\), 1000\)/)
  })

  it('promises an email only for a full build, and never to a visitor without an account', () => {
    const panel = readFileSync(resolve(dir, 'components/BuildProgress.tsx'), 'utf-8')
    expect(panel).toMatch(/kind === 'previews' \? tx\.buildLeavePreviews : tx\.buildLeave/)
    expect(src).toMatch(/!\(user \|\| authLoading\) \? tx\.generateNoteSignedOut : multiStyle && generatePreviews \? tx\.generateNotePreviews : tx\.generateNote/)
  })
})

/** Text nodes, string literals and template text of a source file. */
function shownText(file: string): string[] {
  const sf = ts.createSourceFile(file, readFileSync(file, 'utf-8'), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const out: string[] = []
  const visit = (node: ts.Node) => {
    if (ts.isJsxText(node) || ts.isTemplateHead(node) || ts.isTemplateMiddle(node) || ts.isTemplateTail(node)) out.push(node.getText(sf))
    else if (ts.isStringLiteralLike(node) && !ts.isImportDeclaration(node.parent)) out.push(node.text)
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return out
}

describe('/create claims', () => {
  const sources = filesUnder(dir)

  it('reads every create source', () => {
    expect(sources.length).toBeGreaterThanOrEqual(8)
  })

  it('does not promise a site in 60 seconds', () => {
    for (const file of sources) {
      const text = readFileSync(file, 'utf-8')
      expect(text, file).not.toMatch(/60\s*saat|~\s*60\s*s\b|60\s*sec|sixty seconds|dalam seminit/i)
    }
  })

  it('does not name the model behind the build', () => {
    // What a merchant can read: text nodes and string literals, not the
    // comments engineers leave for each other.
    for (const file of sources.filter(f => /\.tsx?$/.test(f))) {
      const shown = shownText(file).join('\n')
      expect(shown, file).not.toMatch(/powered by (?!ai\b)/i)
      expect(shown, file).not.toMatch(/claude|anthropic|gpt-|glm|gemini|qwen|deepseek|stability/i)
    }
    expect(src).toContain('{tx.poweredBy}')
  })

  it('does not show a publish percentage the page cannot know', () => {
    expect(src).not.toMatch(/Provisioning DNS|>72%</)
    expect(src).not.toMatch(/Stock library/i)
  })
})

describe('/create language', () => {
  // Text a merchant reads must come from the dictionary. These are the
  // names of things, the same in both languages.
  const NAMES = new Set([
    'binaapp', 'AI', 'RM', 'BM', 'EN', 'WhatsApp', 'Facebook', 'Twitter', 'LinkedIn',
    'Bahasa Malaysia', 'English', '📍 Google Map', 'px',
  ])

  function hardCodedText(file: string): string[] {
    const text = readFileSync(file, 'utf-8')
    const sf = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
    const found: string[] = []
    const visit = (node: ts.Node) => {
      if (ts.isJsxText(node)) {
        const t = node.getText(sf).replace(/\s+/g, ' ').trim()
        if (/[A-Za-z]{2}/.test(t) && !NAMES.has(t)) found.push(t)
      } else if (ts.isJsxAttribute(node) && node.initializer && ts.isStringLiteral(node.initializer)) {
        const attr = node.name.getText(sf)
        if (['placeholder', 'title', 'alt', 'aria-label'].includes(attr) && /[A-Za-z]{2}/.test(node.initializer.text)) {
          found.push(`${attr}="${node.initializer.text}"`)
        }
      }
      ts.forEachChild(node, visit)
    }
    visit(sf)
    return found
  }

  it('the page has no text of its own outside the dictionary', () => {
    expect(hardCodedText(resolve(dir, 'page.tsx'))).toEqual([])
  })

  it('the build progress panel has none either', () => {
    expect(hardCodedText(resolve(dir, 'components/BuildProgress.tsx'))).toEqual([])
  })

  it('the device previews take their words from the page', () => {
    for (const name of ['DevicePreview.tsx', 'MultiDevicePreview.tsx']) {
      expect(hardCodedText(resolve(dir, 'components', name)), name).toEqual([])
    }
    expect(src.match(/labels=\{deviceLabels\}/g)?.length).toBe(2)
  })

  it('toasts and errors are not written inline either', () => {
    const inline = src.match(/(toast(\.success|\.error)?|setError|setSubdomainError)\(\s*['"`][^'"`]*[A-Za-z]{3}/g) || []
    expect(inline).toEqual([])
  })
})
