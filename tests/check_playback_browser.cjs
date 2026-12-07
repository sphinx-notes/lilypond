'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { chromium } = require('playwright');

async function main() {
  const directory = path.resolve(process.argv[2]);
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM_EXECUTABLE || '/usr/bin/chromium',
    headless: true, args: ['--no-sandbox', '--autoplay-policy=no-user-gesture-required'],
  });
  const report = { errors: [], players: [] };
  try {
    const page = await browser.newPage({ viewport: { width: 1200, height: 900 } });
    page.on('pageerror', (error) => report.errors.push(error.message));
    await page.goto(pathToFileURL(path.join(directory, 'index.html')).href);
    const roots = page.locator('[data-lilypond-playback]');
    assert.ok(await roots.count() >= 2);
    await page.waitForFunction(() => [...document.querySelectorAll('[data-lilypond-playback]')]
      .every((root) => root.querySelector('audio').readyState >= 2
        && root.querySelectorAll('.measure-background').length > 0));
    assert.ok(await page.locator('img.sphinxnotes-lilypond').count() > 0);
    const ids = await page.locator('[id]').evaluateAll((nodes) => nodes.map((e) => e.id));
    assert.equal(ids.length, new Set(ids).size);
    for (const root of await roots.all()) {
      const timeline = await root.locator('.timeline').evaluate((e) => JSON.parse(e.textContent));
      const audio = root.locator('audio');
      const originalSource = await audio.evaluate((e) => e.src);
      assert.ok(await audio.evaluate((e) => e.duration) >= timeline.duration);
      for (const event of timeline.events) {
        const time = (event.start + event.end) / 2;
        await audio.evaluate(async (audio, time) => {
          await new Promise((resolve) => {
            audio.addEventListener('seeked', resolve, { once: true });
            audio.currentTime = time;
          });
        }, time);
        const expected = [...new Set(timeline.events.filter((e) => e.start <= time && time < e.end).map((e) => e.id))].sort();
        const measure = timeline.measures.find((m) => m.start <= time && time < m.end)?.id;
        await root.evaluate((root, { expected, measure }) => {
          const actual = [...new Set([...root.querySelectorAll('[data-note-id].is-active')].map((e) => e.dataset.noteId))].sort();
          if (JSON.stringify(actual) !== JSON.stringify(expected)) throw Error('Stale note highlight');
          const bars = [...new Set([...root.querySelectorAll('.measure-background.is-active')].map((e) => e.dataset.measureId))];
          if (JSON.stringify(bars) !== JSON.stringify(measure ? [measure] : [])) throw Error('Stale measure highlight');
        }, { expected, measure });
      }
      const first = timeline.events[0];
      const occurrences = timeline.events.filter((e) => e.id === first.id);
      const note = root.locator(`[data-note-id="${first.id}"]`).first();
      await note.click();
      await note.focus();
      await page.keyboard.press('Enter');
      assert.equal(await audio.evaluate((e) => e.paused), true);
      if (occurrences.length > 1) {
        await root.locator('.occurrence-select').selectOption('0');
        assert.equal(await audio.evaluate((e) => e.src), originalSource, 'Legacy track picker intercepted occurrence menu');
      }
      await audio.evaluate(async (audio) => { audio.currentTime = 0; await audio.play(); });
      const next = timeline.events.find((e) => e.start > 0)?.start || 0.2;
      await page.waitForFunction(({ element, time }) => element.currentTime > time,
        { element: await audio.elementHandle(), time: Math.min(next + 0.03, timeline.duration - 0.01) });
      await audio.evaluate((e) => e.pause());
      report.players.push({ events: timeline.events.length, measures: timeline.measures.length,
        duration: timeline.duration, sourceUnchanged: (await audio.evaluate((e) => e.src)) === originalSource });
      await root.evaluate((root) => {
        root.dataset.colorScheme = 'dark';
      });
      assert.equal(await root.locator('svg').first().evaluate((e) => getComputedStyle(e).color), 'rgb(232, 230, 227)');
      await root.evaluate((root) => { root.dataset.colorScheme = 'light'; });
      assert.equal(await root.locator('svg').first().evaluate((e) => getComputedStyle(e).color), 'rgb(32, 37, 43)');
    }
    const legacy = page.locator('div.sphinxnotes-lilypond:not([data-lilypond-playback])').filter({ has: page.locator('select') });
    if (await legacy.count()) {
      const selector = legacy.first().locator('select');
      const value = await selector.locator('option').last().getAttribute('value');
      await selector.selectOption(value);
      assert.equal(await legacy.first().locator('audio').evaluate((e) => e.src), new URL(value, page.url()).href);
      report.legacyAudioSelector = true;
    }
    await page.emulateMedia({ colorScheme: 'dark' });
    await roots.first().evaluate((root) => { root.dataset.colorScheme = 'auto'; });
    assert.equal(await roots.first().locator('svg').first().evaluate((e) => getComputedStyle(e).color), 'rgb(232, 230, 227)');
    await page.locator('body').evaluate((body) => { body.dataset.theme = 'light'; });
    assert.equal(await roots.first().locator('svg').first().evaluate((e) => getComputedStyle(e).color), 'rgb(32, 37, 43)');
    await page.emulateMedia({ media: 'print' });
    assert.equal(await roots.first().locator('svg').first().evaluate((e) => getComputedStyle(e).color), 'rgb(0, 0, 0)');
    assert.equal(await roots.first().locator('.controls').evaluate((e) => getComputedStyle(e).display), 'none');
    await page.emulateMedia({ media: 'screen' });
    report.colorAndPrint = true;
    assert.deepEqual(report.errors, []);
    report.status = 'passed';
    await page.screenshot({ path: path.join(directory, 'playback-browser.png'), fullPage: true });
    fs.writeFileSync(path.join(directory, 'playback-browser.json'), JSON.stringify(report, null, 2) + '\n');
    console.log(JSON.stringify(report));
  } finally {
    await browser.close();
  }
}
main().catch((error) => { console.error(error); process.exitCode = 1; });
