import assert from 'node:assert/strict';
import { test } from 'node:test';
import { mkdtemp } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { resolve, dirname } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build } from 'esbuild';
const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = resolve(await mkdtemp(resolve(tmpdir(), 'rowyn-migrate-')), 'model.mjs');
await build({ entryPoints: [resolve(root, 'src/services/rowynMigrateModel.ts')], outfile: out, bundle: true, format: 'esm', platform: 'node', logLevel: 'silent' });
const m = await import(pathToFileURL(out).href);

test('the offered categories are exactly the fixed backend set', () => {
  assert.deepEqual(m.MIGRATE_CATEGORIES.map((category) => category.key),
    ['documents', 'pictures', 'desktop', 'downloads', 'music', 'videos',
      'bookmarks', 'wallpaper', 'stickynotes', 'fonts', 'gamesaves']);
});

test('the presentation groups partition the category set exactly once', () => {
  const grouped = m.MIGRATE_GROUPS.flatMap((group) => group.categories);
  assert.deepEqual([...grouped].sort(), m.MIGRATE_CATEGORIES.map((category) => category.key).sort());
  assert.equal(new Set(grouped).size, grouped.length);
  for (const group of m.MIGRATE_GROUPS) assert.ok(group.categories.length > 0, group.key);
});

test('the guided order is prepare, data, setup, review', () => {
  assert.deepEqual(m.MOVE_IN_STEPS.map((step) => step.key), ['prepare', 'data', 'setup', 'review']);
  for (const step of m.MOVE_IN_STEPS) {
    assert.ok(step.title.length > 0);
    assert.ok(step.detail.length > 0);
  }
});

test('Start Menu names match whole program names, not prefixes inside other names', () => {
  const matched = m.matchWindowsApps(['Word', 'WordPerfect', 'STEAM', 'Visual Studio Code']);
  assert.deepEqual(matched.map((entry) => entry.label), ['Microsoft Word', 'Steam', 'Visual Studio Code']);
  assert.deepEqual(m.matchWindowsApps([]), []);
});

test('Adobe-class programs match honest alternatives, never a silent Windows claim', () => {
  const matched = m.matchWindowsApps(['Adobe Photoshop 2024', 'Adobe Acrobat Reader', 'Premiere Pro']);
  const byLabel = new Map(matched.map((entry) => [entry.label, entry]));
  assert.equal(byLabel.get('Adobe Photoshop').alternative, 'GIMP (with honest limits)');
  assert.match(byLabel.get('Adobe Photoshop').detail, /no Linux Photoshop/);
  assert.equal(byLabel.get('Adobe Acrobat').alternative, 'Okular');
  assert.equal(byLabel.get('Adobe Premiere Pro').alternative, 'Kdenlive');
});

test('unmatched names form the worklist and the summary carries them', () => {
  const names = ['Word', 'Some Vertical App', 'STEAM', 'Mystery Tool'];
  assert.deepEqual(m.unmatchedWindowsApps(names), ['Some Vertical App', 'Mystery Tool']);
  assert.deepEqual(m.unmatchedWindowsApps([]), []);
  const report = { profile: 'Pat', detail: '', categories: [] };
  const text = m.buildMoveInSummary('/dev/sda1', report, m.matchWindowsApps(names), m.unmatchedWindowsApps(names));
  assert.match(text, /Programs not recognised/);
  assert.match(text, /Some Vertical App/);
  assert.doesNotMatch(text, /Mystery Tool[\s\S]*Matched programs and Rowyn equivalents:\n[\s\S]*Mystery Tool/);
});

test('a detected Windows Steam library is recognised, not unmatched', () => {
  assert.equal(m.hasWindowsSteamLibrary(['steam (windows library)']), true);
  assert.equal(m.hasWindowsSteamLibrary(['Steam']), false);
  assert.deepEqual(m.unmatchedWindowsApps(['Steam (Windows library)']), []);
});

test('the review summary states copies, skips, staged saves and what did not move', () => {
  const report = {
    profile: 'Pat',
    detail: 'Imported 2 file(s) for Pat.',
    categories: [
      { category: 'documents', copied_files: 2, copied_bytes: 2048, skipped: 0, failed: 0, reasons: [] },
      { category: 'gamesaves', copied_files: 1, copied_bytes: 512, skipped: 0, failed: 0, reasons: [] },
      { category: 'music', copied_files: 0, copied_bytes: 0, skipped: 1, failed: 0,
        reasons: ['no Music folder for this profile'] },
    ],
  };
  const text = m.buildMoveInSummary('/dev/nvme0n1p3', report, m.matchWindowsApps(['Word']));
  assert.match(text, /^Rowyn Move In summary/);
  assert.match(text, /Documents: 2 file\(s\) copied \(2\.0 KB\)/);
  assert.match(text, /Game saves are staged in ~\/\.local\/share\/rowyn\/move-in\/game-saves\/Pat/);
  assert.match(text, /Music: no Music folder for this profile/);
  assert.match(text, /Microsoft Word → LibreOffice Writer/);
  assert.match(text, /passwords, cookies/);
  assert.match(text, /only ever read/);
});

test('staged save location names the profile', () => {
  assert.equal(m.stagedSaveLocation('Pat'),
    '~/.local/share/rowyn/move-in/game-saves/Pat');
});

test('category summaries report copied, skipped and failed honestly', () => {
  assert.equal(
    m.categorySummary({ category: 'documents', copied_files: 3, copied_bytes: 2048, skipped: 1, failed: 0, reasons: [] }),
    'Documents: 3 file(s) copied (2.0 KB), 1 skipped');
  assert.equal(
    m.categorySummary({ category: 'wallpaper', copied_files: 0, copied_bytes: 0, skipped: 1, failed: 2, reasons: [] }),
    'Wallpaper: 0 file(s) copied (0 B), 1 skipped, 2 failed');
  assert.equal(m.formatBytes(20 * 1024 * 1024), '20.0 MB');
});
