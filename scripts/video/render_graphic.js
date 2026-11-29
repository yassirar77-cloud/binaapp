#!/usr/bin/env node
/**
 * Jobs 3-4 helper: render an HTML motion graphic to a transparent video or a still.
 *
 *   node scripts/video/render_graphic.js --html docs/marketing/video/graphics-library/stat-card.html \
 *        --data '{"value":"RM 5","label":"sebulan"}' --dur 3 --out project/graphics/b04.mov
 *   node scripts/video/render_graphic.js --html ... --data ... --still 1.2 --out project/stills/b04.png
 *
 * Any HTML works. Animations are written as ordinary CSS animations / Web Animations; the renderer
 * pauses them and seeks every frame exactly (document.getAnimations()), so output is frame-accurate
 * and deterministic. A page can define window.__seek(t) instead for custom JS motion.
 * Data reaches the page as window.DATA (also ?data=<json> in the URL).
 * Output: .mov = ProRes 4444 with alpha (overlay-ready), .webm = VP9 with alpha, .png = still.
 * (HeyGen's Hyperframes is an alternative renderer for the same HTML-first idea; see video-motion skill.)
 */
const { chromium } = require('playwright');
const { spawn } = require('child_process');
const path = require('path');
const fs = require('fs');

function args() {
  const a = { w: 1080, h: 1920, fps: 30, dur: 3, data: '{}' };
  const v = process.argv.slice(2);
  for (let i = 0; i < v.length; i += 2) a[v[i].replace(/^--/, '')] = v[i + 1];
  if (!a.html || !a.out) { console.error('need --html and --out'); process.exit(2); }
  for (const k of ['w', 'h', 'fps', 'dur']) a[k] = Number(a[k]);
  if (a.still !== undefined) a.still = Number(a.still);
  return a;
}

async function main() {
  const a = args();
  const data = JSON.parse(a.data.startsWith('@') ? fs.readFileSync(a.data.slice(1), 'utf8') : a.data);
  fs.mkdirSync(path.dirname(path.resolve(a.out)), { recursive: true });
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: a.w, height: a.h }, deviceScaleFactor: 1 });
  await page.addInitScript((d) => { window.DATA = d; }, data);
  const url = 'file://' + path.resolve(a.html) + '?data=' + encodeURIComponent(JSON.stringify(data));
  await page.goto(url, { waitUntil: 'networkidle' });
  await page.evaluate(() => document.fonts && document.fonts.ready);
  const seek = (t) => page.evaluate((t) => {
    if (typeof window.__seek === 'function') return window.__seek(t);
    for (const an of document.getAnimations()) { an.pause(); an.currentTime = t * 1000; }
  }, t);

  if (a.still !== undefined) {
    await seek(a.still);
    await page.screenshot({ path: a.out, omitBackground: true });
    console.log(`still @${a.still}s -> ${a.out}`);
    return browser.close();
  }
  const ext = path.extname(a.out).toLowerCase();
  const enc = ext === '.webm'
    ? ['-c:v', 'libvpx-vp9', '-pix_fmt', 'yuva420p', '-b:v', '0', '-crf', '28', '-auto-alt-ref', '0']
    : ['-c:v', 'prores_ks', '-profile:v', '4444', '-pix_fmt', 'yuva444p10le', '-vendor', 'apl0'];
  const ff = spawn('ffmpeg', ['-y', '-f', 'image2pipe', '-framerate', String(a.fps), '-c:v', 'png', '-i', '-',
    ...enc, a.out], { stdio: ['pipe', 'ignore', 'pipe'] });
  let err = ''; ff.stderr.on('data', (d) => { err = (err + d).slice(-3000); });
  const frames = Math.round(a.dur * a.fps);
  for (let f = 0; f < frames; f++) {
    await seek(f / a.fps);
    const buf = await page.screenshot({ omitBackground: true });
    if (!ff.stdin.write(buf)) await new Promise((r) => ff.stdin.once('drain', r));
  }
  ff.stdin.end();
  const code = await new Promise((r) => ff.on('close', r));
  await browser.close();
  if (code !== 0) { console.error(err); process.exit(1); }
  console.log(`${frames} frames (${a.dur}s @${a.fps}fps, ${a.w}x${a.h}) -> ${a.out}`);
}
main().catch((e) => { console.error(e); process.exit(1); });
