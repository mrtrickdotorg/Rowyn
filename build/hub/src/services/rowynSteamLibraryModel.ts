// B3: the Steam section leads with the library. These are pure projections of
// the explicit local scan: alphabetical order for a library, one-word curated
// states, a letter tile when Steam has cached no artwork, and a count of how
// many covers the local read actually returned. Nothing here measures, fetches
// or infers a verdict.

import type { RecentPlay } from './rowynMvp';
import { formatLastPlayed, formatPlaytime } from './rowynPlayRecentModel';
import type { CompatVerdict, SteamGame, SteamScan } from './rowynMvpModel';

export interface SteamStateChip {
  label: string;
  tone: string;
}

/** Six months. Past this, the curated notes read as stale rather than merely
 * dated, because an authoritative-looking old matrix is worse than a link. */
export const COMPAT_NOTE_STALE_DAYS = 183;

/** Whole days between a `YYYY-MM-DD` check date and `now`, or null when the
 * date is missing or unparseable. A date ahead of the clock is not stale. */
export function compatNoteAgeDays(reviewedOn: string | null, now = Date.now()): number | null {
  if (!reviewedOn || !/^\d{4}-\d{2}-\d{2}$/.test(reviewedOn)) return null;
  const checked = Date.parse(`${reviewedOn}T00:00:00Z`);
  if (!Number.isFinite(checked)) return null;
  const days = Math.floor((now - checked) / 86_400_000);
  return days < 0 ? 0 : days;
}

const CHIPS: Record<string, string> = {
  native: 'Native',
  proton: 'Proton',
  tweaks: 'Tweaks',
  blocked: 'Blocked',
};

/** One word for the curated state, from the verdict the card already has.
 * The card resolves the app-id verdict once and feeds both the chip and the
 * disclosure; this projection never looks a verdict up a second time. */
export function steamStateChip(verdict: CompatVerdict | null): SteamStateChip | null {
  if (!verdict) return null;
  const label = CHIPS[verdict.status];
  return label ? { label, tone: `is-${verdict.status}` } : null;
}

export type SteamRuntime = 'proton' | 'native' | 'other' | 'unknown';

export interface SteamRuntimeLine {
  state: SteamRuntime;
  label: string;
  /** The sentence the card shows beside the label. */
  text: string;
}

const RUNTIME_LABELS: Record<SteamRuntime, string> = {
  proton: 'Proton',
  native: 'Native',
  other: 'Other tool',
  unknown: 'Unknown',
};

/** Steam's own answer to whether a title starts inside a Proton or Steam Linux
 * Runtime container: the scan's `container` flag plus the CompatToolMapping
 * name it read. `toolsRead` is false when config.vdf could not be parsed, and
 * that is unknown — never native, and never silently gated as if it were. The
 * sentence states the consequence for the per-game GameMode option, because
 * that container is why the option is withheld for those titles. */
export function steamRuntime(game: SteamGame, toolsRead: boolean): SteamRuntimeLine {
  const tool = game.compat_tool?.trim() || null;
  if (!toolsRead) {
    return {
      state: 'unknown',
      label: RUNTIME_LABELS.unknown,
      text: 'Steam’s config.vdf could not be read, so whether this title runs natively or through Proton is unknown, and the per-game GameMode option cannot be gated reliably for it.',
    };
  }
  // The mapping name decides on its own as well as the flag, so a payload
  // from a backend that only reports the tool still reads as a container run.
  const containerTool = /proton|steamlinuxruntime|steam linux runtime/i.test(tool ?? '');
  if (game.container === true || containerTool) {
    return {
      state: 'proton',
      label: RUNTIME_LABELS.proton,
      text: tool
        ? `Steam runs this title through “${tool}”, a Proton or Steam Linux Runtime container with its own /usr and no GameMode client library, so the per-game GameMode option cannot work.`
        : 'Steam runs this title inside a Proton or Steam Linux Runtime container that does not name its tool, and that container has no GameMode client library, so the per-game GameMode option cannot work.',
    };
  }
  if (tool) {
    return {
      state: 'other',
      label: RUNTIME_LABELS.other,
      text: `Steam records “${tool}” as this title’s compatibility tool, which Rowyn does not recognise as Proton or the Steam Linux Runtime; whether it starts in a container is not stated here.`,
    };
  }
  return {
    state: 'native',
    label: RUNTIME_LABELS.native,
    text: 'Steam records no compatibility tool for this title, so it runs its own build in Steam’s sandbox without a Proton container; the per-game GameMode option is not blocked by a container.',
  };
}

/** The scan's own status line: how many folders were read and what was found.
 * The hedge survives only for the case that earns it, an unparsed folder list.
 * What a partial scan skipped or could not reach is stated once, by
 * `steamScanPartialNote` beside the library, rather than repeated here. */
export function steamScanStatus(scan: SteamScan): string {
  if (!scan.available) {
    return 'Steam was not detected in the common native or Flatpak paths, so no library folder was read.';
  }
  const coverage = scan.libraries;
  const folders = coverage?.scanned ?? 0;
  const where = coverage?.list_read
    ? `${folders} library folder(s) Steam lists`
    : 'the Steam install folder — its libraryfolders.vdf could not be read, so a folder on another drive may be missing';
  const found = scan.games.length
    ? `Detected ${scan.games.length} installed title(s) from local Steam manifests in ${where}.`
    : `No fully installed titles were found in ${where}.`;
  return `${found} Compatibility was not tested.`;
}

/** The one place the page states a partial scan: metadata items it skipped and
 * declared folders it could not read, so an unmounted second drive is named
 * instead of hidden behind a warning count. Empty for a clean read, and empty
 * when Steam was not detected, since the status line already says that. */
export function steamScanPartialNote(scan: SteamScan): string {
  if (!scan.available) return '';
  const unavailable = scan.libraries?.unavailable ?? 0;
  // `warnings` counts a declared folder it could not visit too; that folder is
  // named once below, so it is not counted a second time as a skipped item.
  const skipped = Math.max(0, scan.warnings - unavailable);
  if (!skipped && !unavailable) return '';
  const items = skipped
    ? ` ${skipped} library item(s) were skipped or unreadable, so additional titles may be missing.`
    : '';
  const folders = unavailable
    ? ` ${unavailable} folder(s) Steam lists could not be read (an unmounted drive, a card that is not inserted, or a path this user cannot open), so titles on them are not listed.`
    : '';
  return `Partial scan:${items}${folders}`;
}

function compareGames(a: SteamGame, b: SteamGame): number {
  return a.name.localeCompare(b.name, 'en', { sensitivity: 'base' })
    || a.app_id.localeCompare(b.app_id, 'en', { numeric: true });
}

/** Alphabetical, as a library is read; ties fall back to the app id. */
export function sortSteamGames(games: SteamGame[]): SteamGame[] {
  return [...games].sort(compareGames);
}

/** Steam's own play history for one title: `LastPlayed` and its playtime
 * counter, exactly as the recent-play read reported them. */
export interface SteamPlayHistory {
  last_played: number;
  playtime_minutes: number | null;
}

/** The recent-play read keyed by app id, so each card looks its own title up
 * from the read the page already made instead of a second list being walked.
 * Nothing is measured or inferred; a title with no entry has none. */
export function steamPlayIndex(play: RecentPlay | null): Map<string, SteamPlayHistory> {
  const index = new Map<string, SteamPlayHistory>();
  for (const item of play?.games ?? []) {
    index.set(item.app_id, {
      last_played: item.last_played,
      playtime_minutes: item.playtime_minutes,
    });
  }
  return index;
}

/** One card line. A title the profile was read for and has no entry for was
 * never played; an unread profile says unknown instead, so an empty result
 * cannot pass as "never played". */
export function steamPlayLine(
  play: SteamPlayHistory | null,
  historyRead: boolean,
  now: number = Date.now(),
): string {
  if (play) return `${formatPlaytime(play.playtime_minutes)} · ${formatLastPlayed(play.last_played, now)}`;
  if (historyRead) return 'Steam’s profile records no play for this title';
  return 'Play history was not read, so playtime and last played are unknown.';
}

export type SteamSort = 'name' | 'playtime' | 'last-played';

/** The library's order. Name stays the reading order; the other two put the
 * most played or most recent title first, keep a title Steam records no play
 * for last (a missing counter is not zero minutes), and break ties by name so
 * the same library does not reorder between renders. */
export function sortSteamLibrary(
  entries: SteamLibraryEntry[],
  sort: SteamSort,
  play: Map<string, SteamPlayHistory> = new Map(),
): SteamLibraryEntry[] {
  const byName = (a: SteamLibraryEntry, b: SteamLibraryEntry) => compareGames(a.game, b.game);
  const sorted = [...entries];
  if (sort === 'name') return sorted.sort(byName);
  if (sort === 'playtime') {
    const minutes = (entry: SteamLibraryEntry) => play.get(entry.game.app_id)?.playtime_minutes ?? null;
    return sorted.sort((a, b) => {
      const left = minutes(a);
      const right = minutes(b);
      if (left !== right) {
        if (left === null) return 1;
        if (right === null) return -1;
        return right - left;
      }
      return byName(a, b);
    });
  }
  const lastPlayed = (entry: SteamLibraryEntry) => play.get(entry.game.app_id)?.last_played ?? 0;
  return sorted.sort((a, b) => lastPlayed(b) - lastPlayed(a) || byName(a, b));
}

/** The letter tile standing in for absent artwork: up to two initials. */
export function coverInitials(name: string): string {
  const words = name
    .replace(/[™®©]/g, '')
    .split(/[^\p{L}\p{N}]+/u)
    .filter(Boolean)
    .slice(0, 2);
  const initials = words.map((word) => Array.from(word)[0] ?? '').join('').toUpperCase();
  return initials || '?';
}

/** B4: one dated provenance note for the whole Steam library section.
 * It names what the local reads cover, the curated dataset's date and size,
 * and that a title without a note carries no verdict — so no card has to
 * repeat a date or a "not tested" line. */
export function steamLibraryProvenance(
  reviewedOn: string | null,
  verdictCount: number,
  now = Date.now(),
): string {
  const ageDays = compatNoteAgeDays(reviewedOn, now);
  const stale = ageDays !== null && ageDays > COMPAT_NOTE_STALE_DAYS;
  const verdicts = verdictCount && reviewedOn
    ? `Curated compatibility notes cover ${verdictCount} titles and were last checked ${reviewedOn}${stale
      ? ', more than six months ago — treat them as stale and check ProtonDB for current reports'
      : ''}; they are guidance, not Rowyn game validation, and game, launcher or anti-cheat updates can change them. Titles without a note show no verdict.`
    : 'No curated compatibility notes ship with this build, so no title carries a verdict.';
  return `Local reads only: shader pre-caching, play history, installed titles and cover art come from Steam’s own files, with no network request, no launch and no game-file access. ${verdicts} ProtonDB links are community reports, not guarantees.`;
}

export type SteamStateFilter = 'all' | 'native' | 'proton' | 'tweaks' | 'blocked' | 'unreviewed';

export interface SteamLibraryEntry {
  game: SteamGame;
  /** Resolved once, so the chip, the filter and the disclosure agree. */
  verdict: CompatVerdict | null;
}

/** Sort once for reading, then attach the app-id verdict each card shows. The
 * resolver takes the app id only: a scanned title can never borrow a note. */
export function steamLibraryEntries(
  games: SteamGame[],
  verdictFor: (appId: string) => CompatVerdict | null,
): SteamLibraryEntry[] {
  return sortSteamGames(games).map((game) => ({ game, verdict: verdictFor(game.app_id) }));
}

/** Case- and accent-folded, with punctuation read as a space, so "pokemon"
 * finds "Pokémon" and "half life" finds "Half-Life". */
function fold(value: string): string {
  return value
    .normalize('NFKD')
    .replace(/\p{M}/gu, '')
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, ' ')
    .trim();
}

/** A title match on the name, or a prefix match on the app id. Local text
 * only; nothing is sent anywhere to answer it. */
export function steamLibraryMatches(entry: SteamLibraryEntry, query: string): boolean {
  const needle = fold(query.trim());
  if (!needle) return true;
  return fold(entry.game.name).includes(needle) || entry.game.app_id.startsWith(needle);
}

/** Search and curated-state filter, preserving the library's order. */
export function filterSteamLibrary(
  entries: SteamLibraryEntry[],
  query: string,
  state: SteamStateFilter,
): SteamLibraryEntry[] {
  return entries.filter((entry) => {
    if (!steamLibraryMatches(entry, query)) return false;
    if (state === 'all') return true;
    if (state === 'unreviewed') return entry.verdict === null;
    return entry.verdict?.status === state;
  });
}

/** How many of the scanned titles the page can actually show something for. */
export interface SteamLibraryCoverage {
  total: number;
  withVerdict: number;
  covered: number;
}

export function steamLibraryCoverage(entries: SteamLibraryEntry[]): SteamLibraryCoverage {
  return {
    total: entries.length,
    withVerdict: entries.filter((entry) => entry.verdict !== null).length,
    covered: entries.filter((entry) => Boolean(entry.game.cover)).length,
  };
}

/** A large library would otherwise put every base64 cover in the DOM at once.
 * The first covers in reading order render; the rest fall back to the letter
 * tile they already have, and a search or filter brings a cover back in. */
export const STEAM_COVER_BUDGET = 60;

export interface SteamCoverPlan {
  entries: SteamLibraryEntry[];
  budgeted: number;
  covers: number;
}

export function steamLibraryCoverPlan(
  entries: SteamLibraryEntry[],
  limit: number = STEAM_COVER_BUDGET,
): SteamCoverPlan {
  let covers = 0;
  let budgeted = 0;
  const planned = entries.map((entry) => {
    if (!entry.game.cover) return entry;
    if (covers < limit) {
      covers += 1;
      return entry;
    }
    budgeted += 1;
    return { ...entry, game: { ...entry.game, cover: null } };
  });
  return { entries: planned, budgeted, covers };
}

/** One line for the whole library: what the reads cover, how many are on
 * screen, and what the cover budget left as a letter tile. */
export function steamLibraryCoverageNote(
  coverage: SteamLibraryCoverage,
  shown: number,
  budgeted: number,
): string {
  if (!coverage.total) return '';
  const counts = `${coverage.total} installed title(s): ${coverage.withVerdict} carry a curated note, ${coverage.covered} have Steam’s cached cover art.`;
  const filtered = shown === coverage.total ? '' : ` Showing ${shown} under this search and filter.`;
  const budget = budgeted
    ? ` ${budgeted} more cover(s) stay a letter tile under the ${STEAM_COVER_BUDGET}-cover budget; search or filter to bring one in.`
    : '';
  return `${counts}${filtered}${budget} Covers come from Steam’s local appcache/librarycache; no network request was made.`;
}
