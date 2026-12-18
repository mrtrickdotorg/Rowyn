import { useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  rowynMigrateScan,
  rowynMigrateMount,
  rowynMigrateImport,
  rowynMigrateApps,
  rowynMigrateSummary,
} from '../services/rowynMigrate';
import {
  MIGRATE_CATEGORIES,
  MIGRATE_GROUPS,
  MOVE_IN_STEPS,
  APP_ALTERNATIVES,
  buildMoveInSummary,
  categorySummary,
  matchWindowsApps,
  unmatchedWindowsApps,
  hasWindowsSteamLibrary,
  stagedSaveLocation,
  type AppAlternative,
  type ImportReport,
  type WindowsInstall,
} from '../services/rowynMigrateModel';
import { useSectionFollow, type SectionMap } from '../hooks/useSectionFollow';
import '../styles/rowynMvp.css';

const SECTIONS: SectionMap = { MoveIn: 'hub-section-move-in' };

const ALL_KEYS = MIGRATE_CATEGORIES.map((category) => category.key);

export function MoveIn() {
  useSectionFollow(SECTIONS);
  const navigate = useNavigate();
  const [step, setStep] = useState(0);
  const [installs, setInstalls] = useState<WindowsInstall[] | null>(null);
  const [selected, setSelected] = useState<Record<string, Set<string>>>({});
  const [report, setReport] = useState<ImportReport | null>(null);
  const [apps, setApps] = useState<string[] | null>(null);
  const [matched, setMatched] = useState<AppAlternative[]>([]);
  const [status, setStatus] = useState('Not scanned yet. The scan only reads partition and folder names.');
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);

  async function run(pendingMessage: string, action: () => Promise<string>) {
    if (lock.current) return;
    lock.current = true; setBusy(true); setStatus(pendingMessage);
    try { setStatus(await action()); }
    catch (error) { setStatus(`Failed: ${String(error)}`); }
    finally { lock.current = false; setBusy(false); }
  }

  function toggle(profile: string, category: string) {
    setSelected((current) => {
      const next = { ...current };
      const set = new Set(next[profile] ?? ALL_KEYS);
      if (set.has(category)) set.delete(category); else set.add(category);
      next[profile] = set;
      return next;
    });
  }

  function toggleGroup(profile: string, categories: string[], on: boolean) {
    setSelected((current) => {
      const next = { ...current };
      const set = new Set(next[profile] ?? ALL_KEYS);
      for (const key of categories) { if (on) set.add(key); else set.delete(key); }
      next[profile] = set;
      return next;
    });
  }

  function chosen(profile: string): Set<string> {
    return selected[profile] ?? new Set(ALL_KEYS);
  }

  const mountedInstall = installs?.find((install) => install.mounted && install.mountpoint);
  const profileCount = installs?.reduce((sum, install) => sum + install.profiles.length, 0) ?? 0;

  function renderStep() {
    if (step === 0) return <>
      <h2>Prepare</h2>
      <p className="card-copy">Rowyn reads the Windows installation on this machine and copies what you pick. The Windows drive is mounted <strong>read-only</strong>: nothing on it is changed, moved or deleted, and the import never overwrites a file that already exists here.</p>
      <ul className="card-copy">
        <li>Back up anything you cannot lose before starting. A copy is not a backup.</li>
        <li>If Windows uses <strong>BitLocker</strong>, unlock the drive in Windows or decrypt it first — Rowyn cannot open a locked volume.</li>
        <li>Shut Windows down fully, or restart it, before scanning. With <strong>fast startup</strong> on, Windows leaves NTFS volumes hibernated and Rowyn can only mount them read-only.</li>
      </ul>
      <div className="home-actions"><button className="action-button" disabled={busy} onClick={() => run('Scanning for a Windows installation…', async () => {
        const next = await rowynMigrateScan(); setInstalls(next); setReport(null);
        if (!next.length) return 'No NTFS partitions were found. If Windows is on this machine, its drive may be BitLocker-locked or not visible to this scan.';
        const found = next.filter((install) => install.profiles.length);
        return found.length
          ? `Found ${found.length} Windows installation(s) with ${found.reduce((sum, install) => sum + install.profiles.length, 0)} user profile(s).`
          : 'NTFS partition(s) found, but none are mounted with a visible Windows installation yet. Mount one read-only below, or open it once in Files (Dolphin).';
      })}>Scan for Windows</button></div>
      <p className="card-copy" role="status">{status}</p>
      {installs?.map((install) => <article className="rowyn-launcher" key={install.device}>
        <h3>{install.device}</h3>
        {!install.mounted && <><p className="card-copy">Not mounted. Mounting is read-only: Rowyn can look, never touch.</p>
          <div className="home-actions"><button className="action-button" disabled={busy} onClick={() => run(`Mounting ${install.device} read-only…`, async () => {
            const next = await rowynMigrateMount(install.device); setInstalls(next);
            const after = next.find((entry) => entry.device === install.device);
            return after?.profiles.length ? `Mounted. ${after.profiles.length} profile(s) found.` : 'Mounted, but no Windows installation was visible on it.';
          })}>Mount read-only</button></div></>}
        {install.mounted && !install.profiles.length && <p className="card-copy">Mounted at {install.mountpoint}, but it does not look like a Windows installation (no Windows/Users folders).</p>}
        {install.profiles.length > 0 && <p className="card-copy">Profiles: {install.profiles.join(', ')}</p>}
      </article>)}
    </>;

    if (step === 1) return <>
      <h2>Bring your files</h2>
      <p className="card-copy">Existing files here are never overwritten: a file that already exists is skipped and reported. Programs themselves do not move — Windows apps do not run on Linux.</p>
      {!mountedInstall && <p className="card-copy">Mount a Windows installation on the Prepare step first.</p>}
      {mountedInstall?.profiles.map((profile) => <article className="rowyn-launcher" key={profile}>
        <h3>{profile}</h3>
        {MIGRATE_GROUPS.map((group) => {
          const members = group.categories.filter((key) => ALL_KEYS.includes(key));
          const on = members.filter((key) => chosen(profile).has(key)).length;
          return <fieldset key={group.key} className="rowyn-move-group">
            <legend><strong>{group.label}</strong> <span className="card-copy">{on} of {members.length} selected</span></legend>
            <div className="home-actions">
              <button className="action-button" disabled={busy} onClick={() => toggleGroup(profile, members, on !== members.length)}>{on === members.length ? `Clear ${group.label.toLowerCase()}` : `Select all of ${group.label.toLowerCase()}`}</button>
            </div>
            {members.map((key) => {
              const category = MIGRATE_CATEGORIES.find((entry) => entry.key === key);
              if (!category) return null;
              return <label key={key}><input type="checkbox" checked={chosen(profile).has(key)} onChange={() => toggle(profile, key)} /> {category.label} <span className="card-copy">— {category.detail}</span></label>;
            })}
          </fieldset>;
        })}
        {chosen(profile).has('gamesaves') && <p className="card-copy">Game saves land in <code>{stagedSaveLocation(profile)}</code> and stay there until you move them into a game’s own folder. Saves that live only in AppData are not imported; use Ludusavi for those (the Coming from Windows guide explains it).</p>}
        <div className="home-actions"><button className="action-button" disabled={busy || !mountedInstall.mountpoint || chosen(profile).size === 0} onClick={() => run(`Importing ${profile}’s files…`, async () => {
          const next = await rowynMigrateImport(mountedInstall.mountpoint ?? '', profile, [...chosen(profile)]);
          setReport(next);
          setStep(2);
          return next.detail;
        })}>Import selected for {profile}</button></div>
      </article>)}
      {report && <section><h3>Import report — {report.profile}</h3>
        <p className="card-copy">{report.detail}</p>
        {report.categories.map((category) => <div key={category.category}>
          <p className="card-copy">{categorySummary(category)}</p>
          {category.reasons.map((reason) => <p className="card-copy" key={reason}>· {reason}</p>)}
        </div>)}
      </section>}
    </>;

    if (step === 2) return <>
      <h2>Set up Rowyn</h2>
      <p className="card-copy">The scan reads <strong>shortcut names</strong> from the Windows Start Menu — never the programs, their files or their targets. A name is a memory aid, not proof the program is still installed or runs here.</p>
      <div className="home-actions"><button className="action-button" disabled={busy || !mountedInstall} onClick={() => run('Reading Start Menu names…', async () => {
        if (!mountedInstall?.mountpoint) return 'Mount a Windows installation first.';
        const names = await rowynMigrateApps(mountedInstall.mountpoint);
        setApps(names);
        const recognised = matchWindowsApps(names);
        setMatched(recognised);
        const hits = recognised.length;
        return names.length
          ? `Read ${names.length} shortcut name(s); ${hits} match a known Rowyn equivalent.`
          : 'No Start Menu shortcuts were readable on this installation.';
      })}>Read my Windows programs</button></div>
      {apps && apps.length > 0 && <section>
        <h3>Recognised programs</h3>
        {matched.length === 0 && <p className="card-copy">None of the {apps.length} shortcut name(s) matched the table below. Open Apps to search for each one by name.</p>}
        {matched.map((app) => <article className="rowyn-launcher" key={app.label}>
          <h3>{app.label} → {app.alternative}</h3>
          <p className="card-copy">{app.detail}</p>
          <div className="home-actions">
            {app.flatpak && <span className="rowyn-state">{app.flatpak}</span>}
            {app.route && <button className="action-button" onClick={() => navigate(app.route!)}>Open {app.route === '/work' ? 'Work' : app.route === '/play' ? 'Play' : 'Apps'}</button>}
          </div>
        </article>)}
        {matched.length > 0 && matched.length < APP_ALTERNATIVES.length && <p className="card-copy">The table covers the programs converts ask about most; anything else is found by name on the Apps page.</p>}
        {hasWindowsSteamLibrary(apps) && <p className="card-copy">A <strong>Windows Steam library</strong> was detected on this installation. Install Steam on the Play page, add that library folder there, and check each title’s Proton verdict before deleting anything — and back up saves that live only in AppData with Ludusavi first.</p>}
        {unmatchedWindowsApps(apps).length > 0 && <section>
          <h3>Not recognised yet</h3>
          <p className="card-copy">These Start Menu names have no known Rowyn equivalent in the table. Search for each one by name on the Apps page — the list is saved in the Review summary too.</p>
          <ul className="card-copy">{unmatchedWindowsApps(apps).map((name) => <li key={name}>{name}</li>)}</ul>
        </section>}
      </section>}
      {apps && apps.length === 0 && <p className="card-copy">No Start Menu shortcuts were readable — the Apps page searches by name.</p>}
      <section>
        <h3>Connect the rest</h3>
        <ul className="card-copy">
          <li><strong>OneDrive</strong> is a one-time import here, not a sync. Use the web app, or rclone (mount or bisync) as described in <em>Coming from Windows</em> → “What about OneDrive?”.</li>
          <li><strong>Google Drive</strong>: System Settings → Online Accounts adds it to Dolphin directly.</li>
          <li><strong>Network shares</strong>: Dolphin opens <code>smb://</code> locations, and Dolphin’s Properties → Share tab shares a folder to Windows machines.</li>
          <li><strong>Printers</strong>: Work finds driverless printers and adds a queue after you confirm the address.</li>
        </ul>
        <div className="home-actions">
          <button className="action-button" onClick={() => navigate('/work')}>Open Work</button>
          <button className="action-button" onClick={() => navigate('/apps')}>Open Apps</button>
        </div>
        <p className="card-copy">Windows drives stay readable: NTFS and exFAT mount read-write with the kernel drivers, except while Windows has them hibernated or BitLocker-locked.</p>
      </section>
    </>;

    return <>
      <h2>Review</h2>
      {report ? <>
        <p className="card-copy">{report.detail}</p>
        {report.categories.map((category) => <div key={category.category}>
          <p className="card-copy">{categorySummary(category)}</p>
          {category.reasons.map((reason) => <p className="card-copy" key={reason}>· {reason}</p>)}
        </div>)}
        {report.categories.some((category) => category.category === 'gamesaves' && category.copied_files) && <p className="card-copy">Game saves were staged in <code>{stagedSaveLocation(report.profile)}</code>. Move each game’s folder into that game’s own save location — Move In never writes into a live save directory.</p>}
        {report.categories.some((category) => category.category === 'stickynotes' && category.copied_files) && <p className="card-copy">Sticky Notes was copied as a notebook file for reference; no Linux app opens it directly.</p>}
        {report.categories.some((category) => category.category === 'fonts' && category.copied_files) && <p className="card-copy">Your fonts were copied to <code>~/.local/share/fonts/From Windows</code> and the font cache was refreshed. Windows’ own licensed fonts are not copied.</p>}
        <div className="home-actions"><button className="action-button" disabled={busy} onClick={() => run('Saving the summary…', async () => {
          const text = buildMoveInSummary(mountedInstall?.device ?? 'unknown device', report, matched, apps ? unmatchedWindowsApps(apps) : []);
          return rowynMigrateSummary(text);
        })}>Save summary to Downloads</button></div>
      </> : <p className="card-copy">Nothing has been imported yet. Bring your files on the previous step and the report will appear here.</p>}
      <h3>Not moved</h3>
      <ul className="card-copy">
        <li>Windows programs and their settings — see the recognised-programs step for equivalents.</li>
        <li>Passwords, cookies and signed-in browser sessions; only bookmark files are copied.</li>
        <li>Mail stores and Outlook data files.</li>
        <li>Drivers, the Windows registry, and anything inside AppData outside the categories above.</li>
      </ul>
      <p className="card-copy">This is a one-time import, not a sync. If a file still lives in OneDrive, use one of the rclone routes rather than importing again.</p>
      <p className="card-copy" role="status">{status}</p>
    </>;
  }

  return <div className="page-content rowyn-mvp">
    <section className="glass dashboard-card" id="hub-section-move-in">
      <span className="home-eyebrow">Rowyn Move In</span><h1>Move in from Windows</h1>
      <p className="card-copy">{profileCount ? `${profileCount} user profile(s) found on ${installs?.filter((install) => install.profiles.length).length ?? 0} installation(s).` : 'Four steps: prepare the drive, bring your files, set up the new system, then review what happened.'}</p>
      <nav className="rowyn-move-steps" aria-label="Move In steps">
        {MOVE_IN_STEPS.map((entry, index) => <button
          key={entry.key}
          type="button"
          className={`rowyn-move-step${index === step ? ' is-current' : ''}`}
          aria-current={index === step ? 'step' : undefined}
          disabled={busy}
          onClick={() => setStep(index)}
        >
          <strong>{index + 1}. {entry.title}</strong>
          <span>{entry.detail}</span>
        </button>)}
      </nav>
      <div className="rowyn-move-body">{renderStep()}</div>
      <div className="home-actions">
        <button className="action-button" disabled={busy || step === 0} onClick={() => setStep(step - 1)}>Previous</button>
        <button className="action-button" disabled={busy || step === MOVE_IN_STEPS.length - 1} onClick={() => setStep(step + 1)}>Next</button>
      </div>
    </section>
  </div>;
}
