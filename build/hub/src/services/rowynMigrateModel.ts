export interface WindowsInstall {
  device: string;
  mounted: boolean;
  mountpoint: string | null;
  profiles: string[];
}

export interface CategoryReport {
  category: string;
  copied_files: number;
  copied_bytes: number;
  skipped: number;
  failed: number;
  reasons: string[];
}

export interface ImportReport {
  profile: string;
  categories: CategoryReport[];
  detail: string;
}

export interface MigrateCategory {
  key: string;
  label: string;
  detail: string;
}

export interface MigrateCategoryGroup {
  key: string;
  label: string;
  detail: string;
  categories: string[];
}

/** The fixed category set the backend accepts — nothing else is offered. */
export const MIGRATE_CATEGORIES: MigrateCategory[] = [
  { key: 'documents', label: 'Documents', detail: 'Into Documents → From Windows' },
  { key: 'pictures', label: 'Pictures', detail: 'Into Pictures → From Windows' },
  { key: 'desktop', label: 'Desktop', detail: 'Into Desktop → From Windows' },
  { key: 'downloads', label: 'Downloads', detail: 'Into Downloads → From Windows' },
  { key: 'music', label: 'Music', detail: 'Into Music → From Windows' },
  { key: 'videos', label: 'Videos', detail: 'Into Videos → From Windows' },
  { key: 'bookmarks', label: 'Browser bookmarks', detail: 'Chrome/Edge bookmarks converted to an importable HTML file in Documents → Bookmarks; Firefox bookmark files copied as-is, one set per profile' },
  { key: 'wallpaper', label: 'Wallpaper', detail: 'The current Windows wallpaper, copied to Pictures and applied when possible' },
  { key: 'stickynotes', label: 'Sticky Notes', detail: 'The notes notebook copied to Documents → From Windows → Sticky Notes as a file; no Linux app opens it directly' },
  { key: 'fonts', label: 'Your fonts', detail: 'Fonts you installed yourself, into ~/.local/share/fonts/From Windows (Windows’ own licensed fonts are not copied)' },
  { key: 'gamesaves', label: 'Game saves', detail: 'Saved Games and Documents → My Games staged in ~/.local/share/rowyn/move-in/game-saves — separate from live cloud saves, never merged' },
];

/** Presentation groups. Every category belongs to exactly one group. */
export const MIGRATE_GROUPS: MigrateCategoryGroup[] = [
  {
    key: 'files',
    label: 'Your files',
    detail: 'Copied into the matching folder under Home.',
    categories: ['documents', 'pictures', 'desktop', 'downloads', 'music', 'videos'],
  },
  {
    key: 'personal',
    label: 'Browsers and personal bits',
    detail: 'Bookmarks convert to an importable file; wallpaper applies when Rowyn can.',
    categories: ['bookmarks', 'wallpaper', 'stickynotes', 'fonts'],
  },
  {
    key: 'games',
    label: 'Games',
    detail: 'Saves are staged so nothing on the Linux side is overwritten.',
    categories: ['gamesaves'],
  },
];

export interface MoveInStep {
  key: 'prepare' | 'data' | 'setup' | 'review';
  title: string;
  detail: string;
}

/** The guided order: prepare, bring data, set up the new system, review. */
export const MOVE_IN_STEPS: MoveInStep[] = [
  { key: 'prepare', title: 'Prepare', detail: 'Check the Windows drive, back up, and mount it read-only.' },
  { key: 'data', title: 'Bring your files', detail: 'Pick what to copy. Nothing on the Windows side changes.' },
  { key: 'setup', title: 'Set up Rowyn', detail: 'Match the apps you used, then connect cloud storage, shares and printers.' },
  { key: 'review', title: 'Review', detail: 'See what came over, what was skipped, and what needs a manual step.' },
];

export interface AppAlternative {
  /** Lowercase fragments matched against Start Menu shortcut names. */
  match: string[];
  label: string;
  alternative: string;
  detail: string;
  route: '/apps' | '/play' | '/work' | null;
  flatpak: string | null;
}

/**
 * A deliberately small, honest table of the programs converts ask about
 * most. A match only means “you had something with this name”; the page
 * never installs anything from it.
 */
export const APP_ALTERNATIVES: AppAlternative[] = [
  { match: ['microsoft word', 'word'], label: 'Microsoft Word', alternative: 'LibreOffice Writer', detail: 'Opens and saves .docx files; Microsoft 365 web apps are also on Work.', route: '/work', flatpak: 'org.libreoffice.LibreOffice' },
  { match: ['microsoft excel', 'excel'], label: 'Microsoft Excel', alternative: 'LibreOffice Calc', detail: 'Handles .xlsx including formulas; complex macros may need the web app.', route: '/work', flatpak: 'org.libreoffice.LibreOffice' },
  { match: ['microsoft powerpoint', 'powerpoint'], label: 'Microsoft PowerPoint', alternative: 'LibreOffice Impress', detail: 'Opens and saves .pptx; animations can render differently.', route: '/work', flatpak: 'org.libreoffice.LibreOffice' },
  { match: ['outlook'], label: 'Microsoft Outlook', alternative: 'Betterbird', detail: 'Mail and calendar; Microsoft 365 web apps stay available for the rest.', route: '/work', flatpak: 'eu.betterbird.Betterbird' },
  { match: ['steam'], label: 'Steam', alternative: 'Steam (Flatpak)', detail: 'Play page installs it; Proton runs most Windows titles.', route: '/play', flatpak: 'com.valvesoftware.Steam' },
  { match: ['discord'], label: 'Discord', alternative: 'Discord (Flatpak)', detail: 'Screen sharing works through the Flatpak build.', route: '/apps', flatpak: 'com.discordapp.Discord' },
  { match: ['spotify'], label: 'Spotify', alternative: 'Spotify (Flatpak)', detail: 'Same account and playlists.', route: '/apps', flatpak: 'com.spotify.Client' },
  { match: ['obs studio', 'obs'], label: 'OBS Studio', alternative: 'OBS Studio (Flatpak)', detail: 'Capture works; games use PipeWire capture.', route: '/apps', flatpak: 'com.obsproject.Studio' },
  { match: ['vlc'], label: 'VLC', alternative: 'VLC (Flatpak)', detail: 'Plays everything VLC plays on Windows.', route: '/apps', flatpak: 'org.videolan.VLC' },
  { match: ['chrome', 'google chrome'], label: 'Google Chrome', alternative: 'Brave', detail: 'Chromium-based; bookmarks import from the file Move In copies.', route: '/apps', flatpak: 'com.brave.Browser' },
  { match: ['firefox'], label: 'Mozilla Firefox', alternative: 'Firefox (Flatpak)', detail: 'The copied profile files can be imported by Firefox itself.', route: '/apps', flatpak: 'org.mozilla.firefox' },
  { match: ['notepad++'], label: 'Notepad++', alternative: 'Kate', detail: 'Shipped with KDE; syntax highlighting and sessions included.', route: null, flatpak: null },
  { match: ['7-zip'], label: '7-Zip', alternative: 'Ark', detail: 'Shipped with KDE; opens 7z, zip, rar and more.', route: null, flatpak: null },
  { match: ['zoom'], label: 'Zoom', alternative: 'Zoom (Flatpak)', detail: 'Screen sharing needs the portal prompt the first time.', route: '/apps', flatpak: 'us.zoom.Zoom' },
  { match: ['teams'], label: 'Microsoft Teams', alternative: 'Microsoft Teams (web)', detail: 'Teams has no Linux client; the web app works in Brave.', route: '/work', flatpak: null },
  { match: ['visual studio code', 'vscode'], label: 'Visual Studio Code', alternative: 'Visual Studio Code (Flatpak)', detail: 'Same editor and extensions; sign in to sync settings if you used it.', route: '/apps', flatpak: 'com.visualstudio.code' },
  { match: ['slack'], label: 'Slack', alternative: 'Slack (Flatpak)', detail: 'Same workspace and sign-in.', route: '/apps', flatpak: 'com.slack.Slack' },
  { match: ['bitwarden'], label: 'Bitwarden', alternative: 'Bitwarden (Flatpak)', detail: 'Sign in to your vault here — Move In never copies passwords, so this sign-in (or an export from the Windows app) is the migration path.', route: '/apps', flatpak: 'com.bitwarden.desktop' },
  { match: ['photoshop', 'adobe photoshop'], label: 'Adobe Photoshop', alternative: 'GIMP (with honest limits)', detail: 'There is no Linux Photoshop. GIMP covers most photo work, but PSD fidelity, actions and plugins differ; work that must stay Photoshop-native belongs in Bottles or a Windows VM.', route: '/apps', flatpak: 'org.gimp.GIMP' },
  { match: ['illustrator', 'adobe illustrator'], label: 'Adobe Illustrator', alternative: 'Inkscape', detail: 'Vector illustration for most everyday work; Illustrator files open imperfectly both ways.', route: '/apps', flatpak: 'org.inkscape.Inkscape' },
  { match: ['premiere', 'adobe premiere'], label: 'Adobe Premiere Pro', alternative: 'Kdenlive', detail: 'Video editing for typical cuts and exports; complex Premiere projects do not carry over.', route: '/apps', flatpak: 'org.kde.kdenlive' },
  { match: ['lightroom', 'adobe lightroom'], label: 'Adobe Lightroom', alternative: 'Darktable', detail: 'Raw development and cataloguing; your Lightroom adjustments and presets do not transfer.', route: '/apps', flatpak: 'org.darktable.Darktable' },
  { match: ['acrobat', 'adobe acrobat'], label: 'Adobe Acrobat', alternative: 'Okular', detail: 'Reads and annotates PDFs; certified signatures and some forms may not behave identically.', route: '/apps', flatpak: 'org.kde.okular' },
  { match: ['audition', 'adobe audition'], label: 'Adobe Audition', alternative: 'Audacity', detail: 'Audio recording and edits; multitrack sessions do not carry over.', route: '/apps', flatpak: 'org.audacityteam.Audacity' },
];

/**
 * Match Start Menu names against the table. Matching is by exact short
 * name or by the fragment followed by a separator, so “Word” matches while
 * “WordPerfect” does not match “Word”.
 */
function nameMatches(entry: AppAlternative, normalizedName: string): boolean {
  return entry.match.some((fragment) =>
    normalizedName === fragment
    || normalizedName.startsWith(`${fragment} `)
    || normalizedName.startsWith(`${fragment} -`));
}

export function matchWindowsApps(names: string[]): AppAlternative[] {
  const normalized = names.map((name) => name.trim().toLowerCase());
  const matched: AppAlternative[] = [];
  for (const entry of APP_ALTERNATIVES) {
    const hit = normalized.some((name) => nameMatches(entry, name));
    if (hit && !matched.some((existing) => existing.label === entry.label)) matched.push(entry);
  }
  return matched;
}

/** Shortcut names no table entry recognises — the user's own worklist. */
export function unmatchedWindowsApps(names: string[]): string[] {
  return names.filter((name) => {
    const normalized = name.trim().toLowerCase();
    return normalized.length > 0
      && !APP_ALTERNATIVES.some((entry) => nameMatches(entry, normalized));
  });
}

/**
 * The backend adds this pseudo-name when a Windows Steam library
 * (`steamapps/libraryfolders.vdf`) exists on the installation, so the
 * page can point at Play even when no Steam shortcut was scanned.
 */
export const WINDOWS_STEAM_LIBRARY_NAME = 'Steam (Windows library)';

export function hasWindowsSteamLibrary(names: string[]): boolean {
  return names.some((name) => name.trim().toLowerCase()
    === WINDOWS_STEAM_LIBRARY_NAME.toLowerCase());
}

const CATEGORY_LABELS: Record<string, string> = Object.fromEntries(
  MIGRATE_CATEGORIES.map((category) => [category.key, category.label]),
);

export function categoryLabel(key: string): string {
  return CATEGORY_LABELS[key] ?? key;
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export function categorySummary(report: CategoryReport): string {
  const parts = [
    `${categoryLabel(report.category)}: ${report.copied_files} file(s) copied (${formatBytes(report.copied_bytes)})`,
  ];
  if (report.skipped) parts.push(`${report.skipped} skipped`);
  if (report.failed) parts.push(`${report.failed} failed`);
  return parts.join(', ');
}

/** Where game saves land, for the copy the user reads. */
export function stagedSaveLocation(profile: string): string {
  return `~/.local/share/rowyn/move-in/game-saves/${profile}`;
}

/**
 * The plain-text summary the Review step offers to save. It states what
 * was copied, what was skipped, and what still needs a manual step, so
 * the list survives after the page is closed.
 */
export function buildMoveInSummary(device: string, report: ImportReport, apps: AppAlternative[], unmatched: string[] = []): string {
  const lines = [
    'Rowyn Move In summary',
    `Windows installation: ${device}`,
    `Profile: ${report.profile}`,
    '',
    'Copied:',
  ];
  let copied = 0;
  for (const category of report.categories) {
    if (category.copied_files) {
      lines.push(`  ${categorySummary(category)}`);
      copied += category.copied_files;
    }
  }
  if (!copied) lines.push('  nothing was copied');
  const empty = report.categories.filter((category) => !category.copied_files);
  if (empty.length) {
    lines.push('', 'Nothing to copy (or already present):');
    for (const category of empty) lines.push(`  ${categoryLabel(category.category)}`);
  }
  const problems = report.categories.flatMap((category) =>
    category.reasons.map((reason) => `${categoryLabel(category.category)}: ${reason}`));
  if (problems.length) {
    lines.push('', 'Notes:', ...problems.map((problem) => `  ${problem}`));
  }
  if (report.categories.some((category) => category.category === 'gamesaves' && category.copied_files)) {
    lines.push('', `Game saves are staged in ${stagedSaveLocation(report.profile)} — move them into a game's own folder yourself.`);
  }
  lines.push('', 'Matched programs and Rowyn equivalents:');
  if (apps.length) {
    for (const app of apps) lines.push(`  ${app.label} → ${app.alternative}`);
  } else {
    lines.push('  no recognised programs (the Start Menu scan was not run, or found none)');
  }
  if (unmatched.length) {
    lines.push('', 'Programs not recognised (search for each by name on the Apps page):');
    for (const name of unmatched) lines.push(`  ${name}`);
  }
  lines.push(
    '',
    'Not moved: Windows programs themselves, passwords, cookies, browser sessions, mail stores, drivers, and anything inside AppData outside the categories above.',
    'The Windows drive was only ever read.',
  );
  return `${lines.join('\n')}\n`;
}
