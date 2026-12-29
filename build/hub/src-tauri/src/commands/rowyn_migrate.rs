//! Windows migration ("Move In" successor): detect a Windows installation
//! on an NTFS partition, list its user profiles, and copy the categories
//! the user picks into the matching XDG directories.
//!
//! The Windows side is treated as read-only evidence: detection only
//! stats and lists, mounting goes through udisks with the `ro` option,
//! and the importer opens source files read-only and never writes,
//! deletes or renames anything under the Windows mount. Imports never
//! overwrite an existing destination file — a collision is a reported
//! skip, not a silent replacement.
use serde::Serialize;
use std::fs::{self, OpenOptions};
use std::io::{Read, Write};
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use rowyn_shared::system::process::run_bounded_command;
use tauri::Manager;

const MAX_FILES_PER_IMPORT: usize = 20_000;
const MAX_ENTRIES_PER_IMPORT: usize = 200_000;
const MAX_BYTES_PER_IMPORT: u64 = 20 * 1024 * 1024 * 1024;
const MAX_FILE_BYTES: u64 = 4 * 1024 * 1024 * 1024;
const MAX_FAILURE_REASONS: usize = 20;
const MAX_APP_NAMES: usize = 200;
const MAX_START_MENU_ENTRIES: usize = 2_000;
const MAX_TREE_DEPTH: usize = 64;
const MAX_SUMMARY_BYTES: usize = 256 * 1024;

#[derive(Debug, Clone, Serialize)]
pub(crate) struct WindowsInstall {
    device: String,
    mounted: bool,
    mountpoint: Option<String>,
    profiles: Vec<String>,
}

#[derive(Debug, Serialize)]
pub(crate) struct CategoryReport {
    category: String,
    copied_files: usize,
    copied_bytes: u64,
    skipped: usize,
    failed: usize,
    reasons: Vec<String>,
}

#[derive(Debug, Serialize)]
pub(crate) struct ImportReport {
    profile: String,
    categories: Vec<CategoryReport>,
    detail: String,
}

#[derive(Debug, Clone, PartialEq)]
struct Partition {
    device: String,
    mountpoint: Option<String>,
}

/// Parse `lsblk -J -b -o NAME,FSTYPE,MOUNTPOINT` output down to the NTFS
/// partitions (including children of whole disks).
fn ntfs_partitions(lsblk_json: &str) -> Vec<Partition> {
    let Ok(value) = serde_json::from_str::<serde_json::Value>(lsblk_json) else {
        return Vec::new();
    };
    let mut out = Vec::new();
    fn walk(node: &serde_json::Value, out: &mut Vec<Partition>) {
        if node.get("fstype").and_then(|v| v.as_str()) == Some("ntfs") {
            if let Some(name) = node.get("name").and_then(|v| v.as_str()) {
                out.push(Partition {
                    device: format!("/dev/{name}"),
                    mountpoint: node
                        .get("mountpoint")
                        .and_then(|v| v.as_str())
                        .map(str::to_string),
                });
            }
        }
        if let Some(children) = node.get("children").and_then(|v| v.as_array()) {
            for child in children {
                walk(child, out);
            }
        }
    }
    if let Some(devices) = value.get("blockdevices").and_then(|v| v.as_array()) {
        for device in devices {
            walk(device, &mut out);
        }
    }
    out
}

/// Profile directory names that are not real user profiles.
const NON_PROFILE_DIRS: &[&str] = &["Public", "Default", "Default User", "All Users"];

/// If `root` looks like a Windows installation (a Windows directory and a
/// Users tree), return its profile names.
fn windows_profiles(root: &Path) -> Option<Vec<String>> {
    if !root.join("Windows").is_dir() || !root.join("Users").is_dir() {
        return None;
    }
    let mut profiles = Vec::new();
    let entries = std::fs::read_dir(root.join("Users")).ok()?;
    for entry in entries.flatten() {
        let name = entry.file_name().to_string_lossy().into_owned();
        if NON_PROFILE_DIRS.contains(&name.as_str()) {
            continue;
        }
        if entry.file_type().map(|kind| kind.is_dir()).unwrap_or(false) {
            profiles.push(name);
        }
    }
    profiles.sort();
    Some(profiles)
}

fn lsblk_partitions() -> Result<Vec<Partition>, String> {
    let mut command = Command::new("/usr/bin/lsblk");
    command
        .args(["-J", "-b", "-o", "NAME,FSTYPE,MOUNTPOINT"])
        .env("LC_ALL", "C");
    let output = run_bounded_command(command, Duration::from_secs(10))
        .map_err(|_| "Block device scan unavailable.".to_string())?;
    if !output.status.success() || output.stdout.len() > 512_000 {
        return Err("Block device scan failed.".into());
    }
    Ok(ntfs_partitions(&String::from_utf8_lossy(&output.stdout)))
}

fn scan_installs() -> Result<Vec<WindowsInstall>, String> {
    let mut installs = Vec::new();
    for partition in lsblk_partitions()? {
        let (mounted, profiles) = match &partition.mountpoint {
            Some(mountpoint) => {
                let profiles = windows_profiles(Path::new(mountpoint));
                (true, profiles)
            }
            None => (false, None),
        };
        // Unmounted NTFS partitions are reported as candidates (the user
        // may mount them read-only); mounted ones only count when they
        // actually look like Windows installations.
        if partition.mountpoint.is_none() || profiles.is_some() {
            installs.push(WindowsInstall {
                device: partition.device,
                mounted,
                mountpoint: partition.mountpoint,
                profiles: profiles.unwrap_or_default(),
            });
        }
    }
    Ok(installs)
}

#[tauri::command]
pub(crate) async fn rowyn_migrate_scan() -> Result<Vec<WindowsInstall>, String> {
    tauri::async_runtime::spawn_blocking(scan_installs)
        .await
        .map_err(|_| "Windows scan worker failed".to_string())?
}

#[tauri::command]
pub(crate) async fn rowyn_migrate_mount(device: String) -> Result<Vec<WindowsInstall>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        // The device must be one the scan itself reported as an
        // unmounted NTFS partition — never a caller-invented path.
        let partitions = lsblk_partitions()?;
        let known = partitions
            .iter()
            .any(|partition| partition.device == device && partition.mountpoint.is_none());
        if !known {
            return Err("That device is not an unmounted NTFS partition from the scan.".into());
        }
        let mut command = Command::new("/usr/bin/udisksctl");
        command
            .args(["mount", "--no-user-interaction", "-o", "ro", "-b", &device])
            .stdin(Stdio::null());
        let output = run_bounded_command(command, Duration::from_secs(60))
            .map_err(|_| "Mount did not complete.".to_string())?;
        if !output.status.success() {
            return Err("Read-only mount failed. The drive may be hibernated (Windows fast startup) or BitLocker-locked; both must be resolved in Windows. Nothing was written to it.".into());
        }
        scan_installs()
    })
    .await
    .map_err(|_| "Mount worker failed".to_string())?
}

/// The fixed category set: (key, Windows-side relative directory, XDG
/// directory name under HOME to receive it).
const FILE_CATEGORIES: [(&str, &str, &str); 6] = [
    ("documents", "Documents", "Documents"),
    ("pictures", "Pictures", "Pictures"),
    ("desktop", "Desktop", "Desktop"),
    ("downloads", "Downloads", "Downloads"),
    ("music", "Music", "Music"),
    ("videos", "Videos", "Videos"),
];

fn file_categories() -> &'static [(&'static str, &'static str, &'static str)] {
    &FILE_CATEGORIES
}

/// `$XDG_DATA_HOME` when it is an absolute path, else `~/.local/share`.
fn xdg_data_dir(home: &Path) -> PathBuf {
    if let Ok(value) = std::env::var("XDG_DATA_HOME") {
        if value.starts_with('/') {
            return PathBuf::from(value);
        }
    }
    home.join(".local").join("share")
}

fn xdg_dir(home: &Path, name: &str) -> PathBuf {
    let variable = match name {
        "Documents" => "XDG_DOCUMENTS_DIR",
        "Pictures" => "XDG_PICTURES_DIR",
        "Desktop" => "XDG_DESKTOP_DIR",
        "Downloads" => "XDG_DOWNLOAD_DIR",
        "Music" => "XDG_MUSIC_DIR",
        "Videos" => "XDG_VIDEOS_DIR",
        _ => "",
    };
    if !variable.is_empty() {
        if let Ok(value) = std::env::var(variable) {
            if !value.is_empty() {
                return PathBuf::from(value.replace("$HOME", &home.to_string_lossy()));
            }
        }
    }
    home.join(name)
}

struct CopyStats {
    copied_files: usize,
    copied_bytes: u64,
    skipped: usize,
    failed: usize,
    reasons: Vec<String>,
    // Directory entries inspected (files, directories, symlinks, skips and
    // errors alike); unlike copied_files this also bounds traversal work
    // when nothing is copied.
    entries: usize,
    entry_budget_reported: bool,
    // What this category is still allowed to copy/scan, carried over from
    // the categories already processed in the same import request.
    file_budget: usize,
    byte_budget: u64,
    entry_budget: usize,
}

impl Default for CopyStats {
    fn default() -> Self {
        Self::with_budget(MAX_FILES_PER_IMPORT, MAX_BYTES_PER_IMPORT)
    }
}

impl CopyStats {
    fn with_budget(file_budget: usize, byte_budget: u64) -> Self {
        Self::with_limits(file_budget, byte_budget, MAX_ENTRIES_PER_IMPORT)
    }
    fn with_limits(file_budget: usize, byte_budget: u64, entry_budget: usize) -> Self {
        Self {
            copied_files: 0,
            copied_bytes: 0,
            skipped: 0,
            failed: 0,
            reasons: Vec::new(),
            entries: 0,
            entry_budget_reported: false,
            file_budget,
            byte_budget,
            entry_budget,
        }
    }
    fn note_entry_budget(&mut self) {
        if !self.entry_budget_reported {
            self.entry_budget_reported = true;
            self.fail("import entry budget reached; the rest was not copied".into());
        }
    }
    fn fail(&mut self, reason: String) {
        self.failed += 1;
        if self.reasons.len() < MAX_FAILURE_REASONS {
            self.reasons.push(reason);
        }
    }
    fn over_budget(&self) -> bool {
        self.copied_files >= self.file_budget || self.copied_bytes >= self.byte_budget
    }
}

/// Recursively copy `source` into `destination`, never overwriting.
fn copy_tree(source: &Path, destination: &Path, stats: &mut CopyStats) {
    copy_tree_at(source, destination, stats, 0);
}

fn copy_tree_at(source: &Path, destination: &Path, stats: &mut CopyStats, depth: usize) {
    if depth > MAX_TREE_DEPTH {
        stats.fail(format!(
            "directory nesting exceeded {MAX_TREE_DEPTH} levels at {}; not copied",
            source.display()
        ));
        return;
    }
    let entries = match std::fs::read_dir(source) {
        Ok(entries) => entries,
        Err(error) => {
            stats.fail(format!("could not read {}: {error}", source.display()));
            return;
        }
    };
    if let Err(error) = std::fs::create_dir_all(destination) {
        stats.fail(format!("could not create {}: {error}", destination.display()));
        return;
    }
    for entry in entries {
        if stats.entries >= stats.entry_budget {
            stats.note_entry_budget();
            return;
        }
        stats.entries += 1;
        if stats.over_budget() {
            stats.fail("import size/file budget reached; the rest was not copied".into());
            return;
        }
        let entry = match entry {
            Ok(entry) => entry,
            Err(_) => {
                stats.failed += 1;
                continue;
            }
        };
        let kind = match entry.file_type() {
            Ok(kind) => kind,
            Err(_) => {
                stats.failed += 1;
                continue;
            }
        };
        // Symlinks are skipped, not followed: a Windows junction must not
        // pull the import outside the selected profile tree.
        if kind.is_symlink() {
            stats.skipped += 1;
            continue;
        }
        let target = destination.join(entry.file_name());
        if kind.is_dir() {
            copy_tree_at(&entry.path(), &target, stats, depth + 1);
        } else if kind.is_file() {
            copy_one(&entry.path(), &target, stats);
        }
    }
}

fn copy_one(source: &Path, destination: &Path, stats: &mut CopyStats) {
    if destination.exists() {
        stats.skipped += 1;
        return;
    }
    let metadata = match std::fs::metadata(source) {
        Ok(metadata) => metadata,
        Err(error) => {
            stats.fail(format!("could not stat {}: {error}", source.display()));
            return;
        }
    };
    if stats.copied_files >= stats.file_budget
        || metadata.len() > stats.byte_budget.saturating_sub(stats.copied_bytes)
    {
        stats.fail("import size/file budget reached; the rest was not copied".into());
        return;
    }
    if metadata.len() > MAX_FILE_BYTES {
        stats.skipped += 1;
        if stats.reasons.len() < MAX_FAILURE_REASONS {
            stats.reasons.push(format!("skipped oversized file {}", source.display()));
        }
        return;
    }
    // Create the destination exclusively so a collision that appeared after
    // any check is a reported skip, never a silent replacement.
    let mut input = match std::fs::File::open(source) {
        Ok(file) => file,
        Err(error) => {
            stats.fail(format!("could not open {}: {error}", source.display()));
            return;
        }
    };
    let mut output = match OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(destination)
    {
        Ok(file) => file,
        Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => {
            stats.skipped += 1;
            return;
        }
        Err(error) => {
            stats.fail(format!("could not create {}: {error}", destination.display()));
            return;
        }
    };
    let copied = match std::io::copy(&mut input, &mut output) {
        Ok(bytes) => bytes,
        Err(error) => {
            drop(output);
            let _ = std::fs::remove_file(destination);
            stats.fail(format!("could not copy {}: {error}", source.display()));
            return;
        }
    };
    let _ = output.flush();
    drop(output);
    if let Err(error) = std::fs::set_permissions(destination, metadata.permissions()) {
        let _ = std::fs::remove_file(destination);
        stats.fail(format!("could not set permissions on {}: {error}", destination.display()));
        return;
    }
    stats.copied_files += 1;
    stats.copied_bytes += copied;
}

/// Convert a Chrome/Edge Bookmarks JSON document to the Netscape
/// bookmark HTML every browser can import. Unparseable input is an
/// error — the caller reports it instead of writing a broken file.
fn chrome_bookmarks_to_html(json_text: &str) -> Result<String, String> {
    let value: serde_json::Value =
        serde_json::from_str(json_text).map_err(|error| format!("bookmark file unreadable: {error}"))?;
    let roots = value
        .get("roots")
        .and_then(|roots| roots.as_object())
        .ok_or("bookmark file has no roots")?;
    let mut out = String::from(
        "<!DOCTYPE NETSCAPE-Bookmark-file-1>\n<META HTTP-EQUIV=\"Content-Type\" CONTENT=\"text/html; charset=UTF-8\">\n<TITLE>Bookmarks</TITLE>\n<H1>Bookmarks</H1>\n<DL><p>\n",
    );
    fn escape(text: &str) -> String {
        text.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;").replace('"', "&quot;")
    }
    fn walk(node: &serde_json::Value, out: &mut String, depth: usize) {
        let indent = "    ".repeat(depth);
        match node.get("type").and_then(|kind| kind.as_str()) {
            Some("url") => {
                if let (Some(name), Some(url)) = (
                    node.get("name").and_then(|v| v.as_str()),
                    node.get("url").and_then(|v| v.as_str()),
                ) {
                    out.push_str(&format!(
                        "{indent}<DT><A HREF=\"{}\">{}</A>\n",
                        escape(url),
                        escape(name)
                    ));
                }
            }
            Some("folder") => {
                let name = node.get("name").and_then(|v| v.as_str()).unwrap_or("Folder");
                out.push_str(&format!("{indent}<DT><H3>{}</H3>\n{indent}<DL><p>\n", escape(name)));
                if let Some(children) = node.get("children").and_then(|v| v.as_array()) {
                    for child in children {
                        walk(child, out, depth + 1);
                    }
                }
                out.push_str(&format!("{indent}</DL><p>\n"));
            }
            _ => {}
        }
    }
    for root in roots.values() {
        walk(root, &mut out, 1);
    }
    out.push_str("</DL><p>\n");
    Ok(out)
}

/// Read a UTF-8 file without ever holding more than `limit + 1` bytes in
/// memory; a file that grew after its metadata was checked still fails
/// instead of allocating without bound.
fn read_text_limited(source: &Path, limit: u64) -> Result<String, String> {
    let file = fs::File::open(source).map_err(|error| error.to_string())?;
    let mut bytes = Vec::new();
    file.take(limit.saturating_add(1))
        .read_to_end(&mut bytes)
        .map_err(|error| error.to_string())?;
    if bytes.len() as u64 > limit {
        return Err("bookmark file exceeds the import size budget".into());
    }
    String::from_utf8(bytes).map_err(|error| error.to_string())
}

fn import_bookmarks(profile_root: &Path, home: &Path, stats: &mut CopyStats) {
    let destination_dir = home.join("Documents").join("Bookmarks");
    let candidates: Vec<(&str, PathBuf)> = vec![
        (
            "Chrome-bookmarks.html",
            profile_root.join("AppData/Local/Google/Chrome/User Data/Default/Bookmarks"),
        ),
        (
            "Edge-bookmarks.html",
            profile_root.join("AppData/Local/Microsoft/Edge/User Data/Default/Bookmarks"),
        ),
    ];
    for (name, source) in candidates {
        if !source.is_file() {
            continue;
        }
        let metadata = match std::fs::metadata(&source) {
            Ok(metadata) => metadata,
            Err(error) => {
                stats.fail(format!("could not stat bookmarks: {error}"));
                continue;
            }
        };
        if stats.copied_files >= stats.file_budget
            || metadata.len() > stats.byte_budget.saturating_sub(stats.copied_bytes)
        {
            stats.fail("import size/file budget reached; the rest was not copied".into());
            continue;
        }
        if metadata.len() > MAX_FILE_BYTES {
            stats.skipped += 1;
            if stats.reasons.len() < MAX_FAILURE_REASONS {
                stats.reasons.push(format!("skipped oversized file {}", source.display()));
            }
            continue;
        }
        let limit = MAX_FILE_BYTES.min(stats.byte_budget.saturating_sub(stats.copied_bytes));
        match read_text_limited(&source, limit) {
            Ok(text) => match chrome_bookmarks_to_html(&text) {
                Ok(html) => {
                    let bytes = html.len() as u64;
                    if bytes > stats.byte_budget.saturating_sub(stats.copied_bytes) {
                        stats.fail("import size/file budget reached; the rest was not copied".into());
                        continue;
                    }
                    if bytes > MAX_FILE_BYTES {
                        stats.skipped += 1;
                        if stats.reasons.len() < MAX_FAILURE_REASONS {
                            stats.reasons.push(format!("skipped oversized file {name}"));
                        }
                        continue;
                    }
                    if let Err(error) = std::fs::create_dir_all(&destination_dir) {
                        stats.fail(format!("could not create {}: {error}", destination_dir.display()));
                        continue;
                    }
                    let target = destination_dir.join(name);
                    let mut output = match OpenOptions::new()
                        .write(true)
                        .create_new(true)
                        .mode(0o600)
                        .open(&target)
                    {
                        Ok(file) => file,
                        Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => {
                            stats.skipped += 1;
                            continue;
                        }
                        Err(error) => {
                            stats.fail(format!("could not create {name}: {error}"));
                            continue;
                        }
                    };
                    if let Err(error) = output.write_all(html.as_bytes()).and_then(|_| output.flush()) {
                        drop(output);
                        let _ = std::fs::remove_file(&target);
                        stats.fail(format!("could not write {name}: {error}"));
                        continue;
                    }
                    drop(output);
                    stats.copied_files += 1;
                    stats.copied_bytes += bytes;
                }
                Err(error) => stats.fail(format!("{name}: {error}")),
            },
            Err(error) => stats.fail(format!("could not read bookmarks: {error}")),
        }
    }
    // Firefox keeps bookmarks in a profile's bookmarks.html (directly
    // importable) or places.sqlite (copied as-is for Firefox's own
    // restore/import tooling).
    let profiles_dir = profile_root.join("AppData/Roaming/Mozilla/Firefox/Profiles");
    if let Ok(entries) = std::fs::read_dir(&profiles_dir) {
        for entry in entries.flatten() {
            // One destination set per profile: a single shared name made
            // every profile after the first collide and skip silently.
            let profile_name = entry.file_name().to_string_lossy().into_owned();
            for file in ["bookmarks.html", "places.sqlite"] {
                let source = entry.path().join(file);
                if source.is_file() {
                    if let Err(error) = std::fs::create_dir_all(&destination_dir) {
                        stats.fail(format!("could not create {}: {error}", destination_dir.display()));
                        continue;
                    }
                    copy_one(
                        &source,
                        &destination_dir.join(format!("Firefox-{profile_name}-{file}")),
                        stats,
                    );
                }
            }
        }
    }
}

fn import_wallpaper(profile_root: &Path, home: &Path, stats: &mut CopyStats) {
    let themes = profile_root.join("AppData/Roaming/Microsoft/Windows/Themes");
    let source = themes.join("TranscodedWallpaper");
    if !source.is_file() {
        stats.skipped += 1;
        if stats.reasons.len() < MAX_FAILURE_REASONS {
            stats.reasons.push("no current wallpaper file found on the Windows side".into());
        }
        return;
    }
    let pictures = xdg_dir(home, "Pictures");
    if let Err(error) = std::fs::create_dir_all(&pictures) {
        stats.fail(format!("could not create {}: {error}", pictures.display()));
        return;
    }
    let target = pictures.join("windows-wallpaper.jpg");
    let before = stats.copied_files;
    copy_one(&source, &target, stats);
    if stats.copied_files > before {
        // Best-effort apply; the copied file is the deliverable either way.
        let mut command = Command::new("/usr/bin/plasma-apply-wallpaperimage");
        command.arg(&target).stdin(Stdio::null());
        let _ = run_bounded_command(command, Duration::from_secs(15));
    }
}

/// Sticky Notes keeps its notebook in a SQLite file (or the older `.snt`
/// file). It is copied as evidence only — no Linux app imports it, and the
/// page says so rather than implying the notes appear in an app.
fn import_sticky_notes(profile_root: &Path, home: &Path, stats: &mut CopyStats) {
    let destination = home.join("Documents").join("From Windows").join("Sticky Notes");
    let candidates = [
        (
            "plum.sqlite",
            profile_root.join(
                "AppData/Local/Packages/Microsoft.MicrosoftStickyNotes_8wekyb3d8bbwe/LocalState/plum.sqlite",
            ),
        ),
        (
            "StickyNotes.snt",
            profile_root.join("AppData/Roaming/Microsoft/Sticky Notes/StickyNotes.snt"),
        ),
    ];
    let mut found = false;
    for (name, source) in candidates {
        if !source.is_file() {
            continue;
        }
        found = true;
        if let Err(error) = fs::create_dir_all(&destination) {
            stats.fail(format!("could not create {}: {error}", destination.display()));
            return;
        }
        copy_one(&source, &destination.join(name), stats);
    }
    if !found {
        stats.skipped += 1;
        if stats.reasons.len() < MAX_FAILURE_REASONS {
            stats.reasons.push("no Sticky Notes notebook found for this profile".into());
        }
    }
}

/// Fonts a Windows user installed themselves (not the system fonts that
/// ship with Windows, which are licensed to Windows). The destination is
/// the per-user font directory, refreshed with `fc-cache` afterwards.
const FONT_EXTENSIONS: &[&str] = &["ttf", "otf", "ttc", "otc"];

fn import_fonts(profile_root: &Path, data_dir: &Path, stats: &mut CopyStats) {
    let destination = data_dir.join("fonts").join("From Windows");
    let mut found = false;
    for relative in [
        "AppData/Local/Microsoft/Windows/Fonts",
        "AppData/Roaming/Microsoft/Windows/Fonts",
    ] {
        let source = profile_root.join(relative);
        let entries = match fs::read_dir(&source) {
            Ok(entries) => entries,
            Err(_) => continue,
        };
        for entry in entries.flatten() {
            let path = entry.path();
            if !path.is_file() {
                continue;
            }
            let extension = path
                .extension()
                .and_then(|value| value.to_str())
                .unwrap_or("")
                .to_ascii_lowercase();
            if !FONT_EXTENSIONS.contains(&extension.as_str()) {
                continue;
            }
            found = true;
            if let Err(error) = fs::create_dir_all(&destination) {
                stats.fail(format!("could not create {}: {error}", destination.display()));
                return;
            }
            copy_one(&path, &destination.join(entry.file_name()), stats);
        }
    }
    if !found {
        stats.skipped += 1;
        if stats.reasons.len() < MAX_FAILURE_REASONS {
            stats.reasons.push("no per-user font files found for this profile".into());
        }
        return;
    }
    if stats.copied_files > 0 {
        let mut command = Command::new("/usr/bin/fc-cache");
        command.arg("-f").arg(&destination).stdin(Stdio::null());
        let _ = run_bounded_command(command, Duration::from_secs(60));
    }
}

/// Game saves are staged, never merged into a live save directory: the
/// same title on Steam and on Windows would otherwise collide, and GOG/
/// cloud-save clients own those directories. `Saved Games` is Windows'
/// official save location; `Documents/My Games` is the other common one.
/// Everything else lives in `AppData`, which this tool deliberately does
/// not import — the page points at Ludusavi for those.
fn import_game_saves(profile_root: &Path, data_dir: &Path, profile: &str, stats: &mut CopyStats) {
    let destination = data_dir
        .join("rowyn")
        .join("move-in")
        .join("game-saves")
        .join(profile);
    let sources = [
        ("Saved Games", profile_root.join("Saved Games")),
        ("My Games", profile_root.join("Documents").join("My Games")),
    ];
    let mut found = false;
    for (name, source) in sources {
        if !source.is_dir() {
            continue;
        }
        found = true;
        copy_tree(&source, &destination.join(name), stats);
    }
    if !found {
        stats.skipped += 1;
        if stats.reasons.len() < MAX_FAILURE_REASONS {
            stats.reasons.push("no Saved Games or Documents/My Games folder for this profile".into());
        }
    }
}

fn run_import(
    mountpoint: &Path,
    profile: &str,
    categories: &[String],
    home: &Path,
) -> Result<ImportReport, String> {
    run_import_with(mountpoint, profile, categories, home, &xdg_data_dir(home))
}

fn run_import_with(
    mountpoint: &Path,
    profile: &str,
    categories: &[String],
    home: &Path,
    data_dir: &Path,
) -> Result<ImportReport, String> {
    let profiles = windows_profiles(mountpoint)
        .ok_or("That mount no longer looks like a Windows installation.")?;
    if !profiles.iter().any(|found| found == profile) {
        return Err("That profile is not in the detected Windows installation.".into());
    }
    // The profile name comes back from the scan (a real directory name);
    // refuse anything that could escape the Users tree regardless.
    if profile.contains('/') || profile.contains('\\') || profile == ".." || profile == "." {
        return Err("Invalid profile name.".into());
    }
    let profile_root = mountpoint.join("Users").join(profile);
    let allowed: Vec<&str> = vec![
        "documents", "pictures", "desktop", "downloads", "music", "videos",
        "bookmarks", "wallpaper", "stickynotes", "fonts", "gamesaves",
    ];
    let mut reports = Vec::new();
    let mut totals = (0usize, 0usize, 0usize);
    let mut remaining_files = MAX_FILES_PER_IMPORT;
    let mut remaining_bytes = MAX_BYTES_PER_IMPORT;
    let mut remaining_entries = MAX_ENTRIES_PER_IMPORT;
    for category in categories {
        if !allowed.contains(&category.as_str()) {
            return Err(format!("Unsupported category: {category}"));
        }
        let mut stats = CopyStats::with_limits(remaining_files, remaining_bytes, remaining_entries);
        match category.as_str() {
            "bookmarks" => import_bookmarks(&profile_root, home, &mut stats),
            "wallpaper" => import_wallpaper(&profile_root, home, &mut stats),
            "stickynotes" => import_sticky_notes(&profile_root, home, &mut stats),
            "fonts" => import_fonts(&profile_root, data_dir, &mut stats),
            "gamesaves" => import_game_saves(&profile_root, data_dir, profile, &mut stats),
            key => {
                let (_, windows_dir, xdg_name) = file_categories()
                    .iter()
                    .copied()
                    .find(|(known, _, _)| *known == key)
                    .ok_or("category vanished")?;
                let source = profile_root.join(windows_dir);
                if source.is_dir() {
                    let destination = xdg_dir(home, xdg_name).join("From Windows");
                    copy_tree(&source, &destination, &mut stats);
                } else {
                    stats.skipped += 1;
                    if stats.reasons.len() < MAX_FAILURE_REASONS {
                        stats.reasons.push(format!("no {windows_dir} folder for this profile"));
                    }
                }
            }
        }
        totals.0 += stats.copied_files;
        totals.1 += stats.skipped;
        totals.2 += stats.failed;
        remaining_files = remaining_files.saturating_sub(stats.copied_files);
        remaining_bytes = remaining_bytes.saturating_sub(stats.copied_bytes);
        remaining_entries = remaining_entries.saturating_sub(stats.entries);
        reports.push(CategoryReport {
            category: category.clone(),
            copied_files: stats.copied_files,
            copied_bytes: stats.copied_bytes,
            skipped: stats.skipped,
            failed: stats.failed,
            reasons: stats.reasons,
        });
    }
    Ok(ImportReport {
        profile: profile.to_string(),
        categories: reports,
        detail: format!(
            "Imported {} file(s) for {profile}; {} skipped, {} failed. The Windows drive was only read, never written.",
            totals.0, totals.1, totals.2
        ),
    })
}

#[tauri::command]
pub(crate) async fn rowyn_migrate_import(
    mountpoint: String,
    profile: String,
    categories: Vec<String>,
) -> Result<ImportReport, String> {
    let home = std::env::var_os("HOME")
        .map(PathBuf::from)
        .ok_or_else(|| "Could not locate the current user's home directory.".to_string())?;
    tauri::async_runtime::spawn_blocking(move || {
        // The mountpoint must be a currently detected Windows install.
        let installs = scan_installs()?;
        let known = installs
            .iter()
            .any(|install| install.mountpoint.as_deref() == Some(mountpoint.as_str()) && install.mounted);
        if !known {
            return Err("That Windows installation is not currently mounted.".into());
        }
        run_import(Path::new(&mountpoint), &profile, &categories, &home)
    })
    .await
    .map_err(|_| "Import worker failed".to_string())?
}

/// Collect program names from the Start Menu of a Windows installation.
///
/// Only the `.lnk` file *names* are read (never their targets), depth is
/// bounded, and the list is capped. This is a memory aid for the "set up
/// Rowyn" step: the page maps the names it recognises to Linux
/// alternatives. A shortcut name is not proof the program still exists.
fn start_menu_names(mountpoint: &Path) -> Vec<String> {
    fn walk(directory: &Path, depth: usize, out: &mut Vec<String>) {
        if depth > 4 || out.len() >= MAX_APP_NAMES {
            return;
        }
        let Ok(entries) = fs::read_dir(directory) else {
            return;
        };
        for (index, entry) in entries.flatten().enumerate() {
            if index >= MAX_START_MENU_ENTRIES || out.len() >= MAX_APP_NAMES {
                return;
            }
            let Ok(kind) = entry.file_type() else {
                continue;
            };
            if kind.is_symlink() {
                continue;
            }
            let path = entry.path();
            if kind.is_dir() {
                walk(&path, depth + 1, out);
            } else if kind.is_file()
                && path
                    .extension()
                    .and_then(|value| value.to_str())
                    .map(|value| value.eq_ignore_ascii_case("lnk"))
                    .unwrap_or(false)
            {
                if let Some(name) = path.file_stem().and_then(|value| value.to_str()) {
                    let name = name.trim();
                    if !name.is_empty() {
                        out.push(name.to_string());
                    }
                }
            }
        }
    }
    let mut names = Vec::new();
    walk(
        &mountpoint.join("ProgramData/Microsoft/Windows/Start Menu/Programs"),
        0,
        &mut names,
    );
    for profile in windows_profiles(mountpoint).unwrap_or_default() {
        walk(
            &mountpoint
                .join("Users")
                .join(profile)
                .join("AppData/Roaming/Microsoft/Windows/Start Menu/Programs"),
            0,
            &mut names,
        );
    }
    // A Windows Steam library is evidence the Start Menu may not show
    // (Steam itself might only be a shortcut away). Report it as a
    // pseudo-name so the page can point at Play's Proton checks.
    for library in [
        "Program Files (x86)/Steam/steamapps/libraryfolders.vdf",
        "Program Files/Steam/steamapps/libraryfolders.vdf",
    ] {
        if mountpoint.join(library).is_file() {
            names.push("Steam (Windows library)".to_string());
            break;
        }
    }
    names.sort_by_key(|name| name.to_ascii_lowercase());
    names.dedup_by(|left, right| left.eq_ignore_ascii_case(right));
    names.truncate(MAX_APP_NAMES);
    names
}

#[tauri::command]
pub(crate) async fn rowyn_migrate_apps(mountpoint: String) -> Result<Vec<String>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let installs = scan_installs()?;
        let known = installs
            .iter()
            .any(|install| install.mountpoint.as_deref() == Some(mountpoint.as_str()) && install.mounted);
        if !known {
            return Err("That Windows installation is not currently mounted.".into());
        }
        Ok(start_menu_names(Path::new(&mountpoint)))
    })
    .await
    .map_err(|_| "Start Menu scan worker failed".to_string())?
}

/// Save the user's own review text to Downloads. Same discipline as the
/// Diagnostics export: a fixed name, `0600`, `O_NOFOLLOW`, create-new, and
/// nothing overwritten.
#[tauri::command]
pub(crate) async fn rowyn_migrate_summary(
    app: tauri::AppHandle,
    summary: String,
) -> Result<String, String> {
    if summary.len() > MAX_SUMMARY_BYTES {
        return Err("Summary exceeds size limit.".into());
    }
    let directory = app
        .path()
        .download_dir()
        .map_err(|_| "Downloads directory unavailable")?;
    tauri::async_runtime::spawn_blocking(move || save_summary(&directory, &summary))
        .await
        .map_err(|_| "Summary worker failed".to_string())?
}

fn save_summary(directory: &Path, summary: &str) -> Result<String, String> {
    if summary.len() > MAX_SUMMARY_BYTES {
        return Err("Summary exceeds size limit.".into());
    }
    if !directory.is_dir() {
        return Err("Downloads directory does not exist; nothing saved.".into());
    }
    let timestamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    let name = format!("rowyn-move-in-{timestamp}.txt");
    let path = directory.join(&name);
    let mut file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .custom_flags(libc::O_NOFOLLOW)
        .open(&path)
        .map_err(|_| "Could not create the summary; nothing overwritten.")?;
    if file
        .write_all(summary.as_bytes())
        .and_then(|_| file.sync_all())
        .is_err()
    {
        let _ = fs::remove_file(&path);
        return Err("Could not finish saving the summary.".into());
    }
    Ok(format!("Saved {name} in Downloads."))
}

#[cfg(test)]
#[path = "rowyn_migrate_tests.rs"]
mod tests;