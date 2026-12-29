use super::*;
use std::fs;

fn windows_tree(base: &Path) -> PathBuf {
    let root = base.join("win");
    fs::create_dir_all(root.join("Windows")).unwrap();
    let profile = root.join("Users").join("Pat");
    for dir in ["Documents", "Pictures", "Desktop", "Downloads"] {
        fs::create_dir_all(profile.join(dir)).unwrap();
    }
    fs::create_dir_all(root.join("Users").join("Public")).unwrap();
    fs::write(profile.join("Documents").join("taxes.txt"), b"1040").unwrap();
    fs::write(profile.join("Documents").join("notes.txt"), b"hello").unwrap();
    fs::write(profile.join("Pictures").join("cat.jpg"), b"\xff\xd8").unwrap();
    root
}

#[test]
fn lsblk_parse_keeps_only_ntfs_with_children() {
    let json = r#"{"blockdevices":[
      {"name":"sda","fstype":null,"mountpoint":null,"children":[
        {"name":"sda1","fstype":"vfat","mountpoint":"/boot/efi"},
        {"name":"sda2","fstype":"ntfs","mountpoint":null},
        {"name":"sda3","fstype":"ntfs","mountpoint":"/run/media/u/WIN"}]},
      {"name":"nvme0n1p1","fstype":"ext4","mountpoint":"/"}]}"#;
    let partitions = ntfs_partitions(json);
    assert_eq!(partitions.len(), 2);
    assert_eq!(partitions[0].device, "/dev/sda2");
    assert_eq!(partitions[0].mountpoint, None);
    assert_eq!(partitions[1].mountpoint.as_deref(), Some("/run/media/u/WIN"));
    assert!(ntfs_partitions("not json").is_empty());
}

#[test]
fn profiles_detected_and_system_dirs_excluded() {
    let temp = tempfile::tempdir().unwrap();
    let root = windows_tree(temp.path());
    let profiles = windows_profiles(&root).unwrap();
    assert_eq!(profiles, vec!["Pat".to_string()]);
    // A plain data NTFS root is not a Windows installation.
    let plain = temp.path().join("plain");
    fs::create_dir_all(plain.join("Users")).unwrap();
    assert!(windows_profiles(&plain).is_none());
}

#[test]
fn import_copies_categories_and_never_overwrites() {
    let temp = tempfile::tempdir().unwrap();
    let root = windows_tree(temp.path());
    let home = temp.path().join("home");
    fs::create_dir_all(&home).unwrap();
    let report = run_import(
        &root,
        "Pat",
        &["documents".into(), "pictures".into()],
        &home,
    )
    .unwrap();
    assert_eq!(report.categories[0].copied_files, 2);
    assert_eq!(report.categories[1].copied_files, 1);
    let copied = home.join("Documents").join("From Windows").join("taxes.txt");
    assert_eq!(fs::read(&copied).unwrap(), b"1040");
    // Second run: everything already exists -> all skipped, no failures.
    let again = run_import(&root, "Pat", &["documents".into()], &home).unwrap();
    assert_eq!(again.categories[0].copied_files, 0);
    assert_eq!(again.categories[0].skipped, 2);
    assert_eq!(again.categories[0].failed, 0);
}

#[test]
fn import_refuses_unknown_profile_and_category() {
    let temp = tempfile::tempdir().unwrap();
    let root = windows_tree(temp.path());
    let home = temp.path().join("home");
    fs::create_dir_all(&home).unwrap();
    assert!(run_import(&root, "../Pat", &["documents".into()], &home).is_err());
    assert!(run_import(&root, "Nobody", &["documents".into()], &home).is_err());
    assert!(run_import(&root, "Pat", &["everything".into()], &home).is_err());
}

#[test]
fn copy_tree_stops_at_the_depth_bound() {
    let temp = tempfile::tempdir().unwrap();
    let source = temp.path().join("source");
    let mut deep = source.clone();
    for index in 0..=MAX_TREE_DEPTH + 1 {
        deep = deep.join(format!("d{index}"));
    }
    fs::create_dir_all(&deep).unwrap();
    fs::write(deep.join("file.txt"), b"x").unwrap();
    let destination = temp.path().join("dest");
    let mut stats = CopyStats::default();
    copy_tree(&source, &destination, &mut stats);
    assert_eq!(stats.copied_files, 0);
    assert!(stats.failed > 0);
    assert!(stats
        .reasons
        .iter()
        .any(|reason| reason.contains("nesting exceeded")));
}

#[test]
fn copy_one_respects_remaining_budget_and_never_overwrites() {
    let temp = tempfile::tempdir().unwrap();
    let source = temp.path().join("source.bin");
    fs::write(&source, b"0123456789").unwrap();
    let destination = temp.path().join("dest.bin");
    let mut too_small = CopyStats::with_budget(10, 5);
    copy_one(&source, &destination, &mut too_small);
    assert_eq!(too_small.copied_files, 0);
    assert!(too_small.failed > 0);
    assert!(!destination.exists());
    let mut enough = CopyStats::with_budget(1, 10);
    copy_one(&source, &destination, &mut enough);
    assert_eq!(enough.copied_files, 1);
    assert_eq!(enough.copied_bytes, 10);
    assert_eq!(fs::read(&destination).unwrap(), b"0123456789");
    // A second copy of a file with the same destination is a skip, not a
    // replacement, even with budget available.
    fs::write(&source, b"changed!").unwrap();
    copy_one(&source, &destination, &mut enough);
    assert_eq!(enough.skipped, 1);
    assert_eq!(fs::read(&destination).unwrap(), b"0123456789");
}

#[test]
fn chrome_bookmarks_convert_to_importable_html() {
    let json = r#"{"roots":{"bookmark_bar":{"type":"folder","name":"Bookmarks bar","children":[
      {"type":"url","name":"Example & <Co>","url":"https://example.com/?a=1&b=2"},
      {"type":"folder","name":"Work","children":[
        {"type":"url","name":"Docs","url":"https://docs.example.com/"}]}]},
      "other":{"type":"folder","name":"Other","children":[]}}}"#;
    let html = chrome_bookmarks_to_html(json).unwrap();
    assert!(html.contains("NETSCAPE-Bookmark-file-1"));
    assert!(html.contains("Example &amp; &lt;Co&gt;"));
    assert!(html.contains("https://example.com/?a=1&amp;b=2"));
    assert!(html.contains("<H3>Work</H3>"));
    assert!(chrome_bookmarks_to_html("{broken").is_err());
    assert!(chrome_bookmarks_to_html("{}").is_err());
}

#[test]
fn copy_tree_stops_at_the_entry_budget_even_when_nothing_is_copied() {
    let temp = tempfile::tempdir().unwrap();
    let source = temp.path().join("source");
    for index in 0..10 {
        fs::create_dir_all(source.join(format!("empty-{index}"))).unwrap();
    }
    let destination = temp.path().join("dest");
    let mut stats = CopyStats::with_limits(100, 1024, 3);
    copy_tree(&source, &destination, &mut stats);
    assert_eq!(stats.entries, 3);
    assert_eq!(stats.copied_files, 0);
    assert!(stats.failed > 0);
    assert!(stats
        .reasons
        .iter()
        .any(|reason| reason.contains("entry budget")));
    assert_eq!(fs::read_dir(&destination).unwrap().count(), 3);

    // Destination collisions are skips for the file budget but still consume
    // traversal entries, so a colliding tree is bounded too.
    let colliding = temp.path().join("colliding-source");
    let landing = temp.path().join("colliding-dest");
    fs::create_dir_all(&colliding).unwrap();
    fs::create_dir_all(&landing).unwrap();
    for index in 0..6 {
        let name = format!("file-{index}.txt");
        fs::write(colliding.join(&name), b"new").unwrap();
        fs::write(landing.join(&name), b"old").unwrap();
    }
    let mut collisions = CopyStats::with_limits(100, 1024, 2);
    copy_tree(&colliding, &landing, &mut collisions);
    assert_eq!(collisions.entries, 2);
    assert_eq!(collisions.skipped, 2);
    assert_eq!(collisions.copied_files, 0);
    assert!(collisions.failed > 0);
    assert!(fs::read(landing.join("file-0.txt")).unwrap() == b"old");
}

#[test]
fn chrome_bookmarks_obey_input_and_output_budgets_and_never_overwrite() {
    let temp = tempfile::tempdir().unwrap();
    let profile = temp.path().join("profile");
    let bookmarks = profile.join("AppData/Local/Google/Chrome/User Data/Default/Bookmarks");
    fs::create_dir_all(bookmarks.parent().unwrap()).unwrap();
    let json = r#"{"roots":{"bookmark_bar":{"type":"folder","name":"Bar","children":[
      {"type":"url","name":"Example","url":"https://example.com/"}]}}}"#;
    fs::write(&bookmarks, json).unwrap();
    let home = temp.path().join("home");
    fs::create_dir_all(&home).unwrap();
    let destination = home.join("Documents/Bookmarks/Chrome-bookmarks.html");

    // Input larger than the remaining byte budget: refused before conversion,
    // nothing is written, and the budget is accounted as a failure.
    let mut too_small = CopyStats::with_budget(10, (json.len() - 1) as u64);
    import_bookmarks(&profile, &home, &mut too_small);
    assert_eq!(too_small.copied_files, 0);
    assert!(too_small.failed > 0);
    assert!(!destination.exists());

    // The generated HTML is larger than the JSON: a budget that fits the
    // input but not the expanded HTML must also refuse to write.
    let mut fits_input = CopyStats::with_budget(10, json.len() as u64);
    import_bookmarks(&profile, &home, &mut fits_input);
    assert_eq!(fits_input.copied_files, 0);
    assert!(fits_input.failed > 0);
    assert!(!destination.exists());

    // Enough budget writes once; a collision is a skip, never a replacement.
    let mut enough = CopyStats::with_budget(10, 64 * 1024);
    import_bookmarks(&profile, &home, &mut enough);
    assert_eq!(enough.copied_files, 1);
    assert!(destination.exists());
    let html = fs::read_to_string(&destination).unwrap();
    assert!(html.contains("https://example.com/"));

    fs::write(&bookmarks, r#"{"roots":{"bookmark_bar":{"type":"folder","name":"Changed","children":[]}}}"#).unwrap();
    let mut second = CopyStats::with_budget(10, 64 * 1024);
    import_bookmarks(&profile, &home, &mut second);
    assert_eq!(second.copied_files, 0);
    assert_eq!(second.skipped, 1);
    assert_eq!(fs::read_to_string(&destination).unwrap(), html);
}

#[test]
fn imported_categories_cover_media_and_new_personal_sources() {
    let temp = tempfile::tempdir().unwrap();
    let root = windows_tree(temp.path());
    let profile = root.join("Users").join("Pat");
    fs::create_dir_all(profile.join("Music/Albums")).unwrap();
    fs::write(profile.join("Music/Albums/song.flac"), b"fLaC").unwrap();
    fs::create_dir_all(profile.join("Videos")).unwrap();
    fs::write(profile.join("Videos/clip.mp4"), b"mp4").unwrap();
    let home = temp.path().join("home");
    let data = temp.path().join("data");
    fs::create_dir_all(&home).unwrap();
    fs::create_dir_all(&data).unwrap();
    let report = run_import_with(
        &root,
        "Pat",
        &["music".into(), "videos".into()],
        &home,
        &data,
    )
    .unwrap();
    assert_eq!(report.categories[0].copied_files, 1);
    assert_eq!(report.categories[1].copied_files, 1);
    assert!(home.join("Music/From Windows/Albums/song.flac").exists());
    assert!(home.join("Videos/From Windows/clip.mp4").exists());
}

#[test]
fn sticky_notes_and_user_fonts_are_copied_as_evidence() {
    let temp = tempfile::tempdir().unwrap();
    let root = windows_tree(temp.path());
    let profile = root.join("Users").join("Pat");
    let state = profile.join(
        "AppData/Local/Packages/Microsoft.MicrosoftStickyNotes_8wekyb3d8bbwe/LocalState",
    );
    fs::create_dir_all(&state).unwrap();
    fs::write(state.join("plum.sqlite"), b"SQLite format 3").unwrap();
    let fonts = profile.join("AppData/Local/Microsoft/Windows/Fonts");
    fs::create_dir_all(&fonts).unwrap();
    fs::write(fonts.join("MyFont.ttf"), b"font").unwrap();
    fs::write(fonts.join("notes.txt"), b"not a font").unwrap();
    let home = temp.path().join("home");
    let data = temp.path().join("data");
    fs::create_dir_all(&home).unwrap();
    fs::create_dir_all(&data).unwrap();
    let report = run_import_with(
        &root,
        "Pat",
        &["stickynotes".into(), "fonts".into()],
        &home,
        &data,
    )
    .unwrap();
    assert_eq!(report.categories[0].copied_files, 1);
    assert!(home
        .join("Documents/From Windows/Sticky Notes/plum.sqlite")
        .exists());
    assert_eq!(report.categories[1].copied_files, 1);
    assert!(data.join("fonts/From Windows/MyFont.ttf").exists());
    assert!(!data.join("fonts/From Windows/notes.txt").exists());
}

#[test]
fn game_saves_are_staged_not_merged_and_appdata_saves_are_not_imported() {
    let temp = tempfile::tempdir().unwrap();
    let root = windows_tree(temp.path());
    let profile = root.join("Users").join("Pat");
    fs::create_dir_all(profile.join("Saved Games/My Game")).unwrap();
    fs::write(profile.join("Saved Games/My Game/slot1.sav"), b"save").unwrap();
    fs::create_dir_all(profile.join("Documents/My Games/Other/Profile")).unwrap();
    fs::write(profile.join("Documents/My Games/Other/Profile/p.sav"), b"p").unwrap();
    fs::create_dir_all(profile.join("AppData/Roaming/Publisher/Game/Saves")).unwrap();
    fs::write(
        profile.join("AppData/Roaming/Publisher/Game/Saves/x.sav"),
        b"x",
    )
    .unwrap();
    let home = temp.path().join("home");
    let data = temp.path().join("data");
    fs::create_dir_all(&home).unwrap();
    fs::create_dir_all(&data).unwrap();
    let report =
        run_import_with(&root, "Pat", &["gamesaves".into()], &home, &data).unwrap();
    assert_eq!(report.categories[0].copied_files, 2);
    let staged = data.join("rowyn/move-in/game-saves/Pat");
    assert!(staged.join("Saved Games/My Game/slot1.sav").exists());
    assert!(staged.join("My Games/Other/Profile/p.sav").exists());
    assert!(!staged.join("AppData").exists());
    assert!(!home.join(".local/share").join("Publisher").exists());
}

#[test]
fn start_menu_names_are_shortcut_stems_only_and_bounded() {
    let temp = tempfile::tempdir().unwrap();
    let root = windows_tree(temp.path());
    let programs = root.join("ProgramData/Microsoft/Windows/Start Menu/Programs");
    fs::create_dir_all(programs.join("Vendor")).unwrap();
    fs::write(programs.join("Word.lnk"), b"shortcut").unwrap();
    fs::write(programs.join("Vendor/Editor.lnk"), b"shortcut").unwrap();
    fs::write(programs.join("notes.txt"), b"not a shortcut").unwrap();
    let names = start_menu_names(&root);
    assert!(names.contains(&"Word".to_string()));
    assert!(names.contains(&"Editor".to_string()));
    assert!(!names.contains(&"notes".to_string()));
    for name in &names {
        assert!(!name.ends_with(".lnk"));
    }
}

#[test]
fn summary_save_refuses_to_overwrite_and_is_private() {
    let temp = tempfile::tempdir().unwrap();
    let downloads = temp.path().join("Downloads");
    fs::create_dir_all(&downloads).unwrap();
    let message = save_summary(&downloads, "Move In summary\n").unwrap();
    assert!(message.starts_with("Saved rowyn-move-in-"));
    let mut entries = fs::read_dir(&downloads).unwrap().flatten();
    let file = entries.next().expect("summary file").path();
    assert_eq!(fs::read(&file).unwrap(), b"Move In summary\n");
    use std::os::unix::fs::PermissionsExt;
    assert_eq!(fs::metadata(&file).unwrap().permissions().mode() & 0o777, 0o600);
    assert!(save_summary(&temp.path().join("missing"), "x").is_err());
}

#[test]
fn bookmarks_and_wallpaper_import_from_fixture_tree() {
    let temp = tempfile::tempdir().unwrap();
    let root = windows_tree(temp.path());
    let profile = root.join("Users").join("Pat");
    let chrome = profile.join("AppData/Local/Google/Chrome/User Data/Default");
    fs::create_dir_all(&chrome).unwrap();
    fs::write(
        chrome.join("Bookmarks"),
        r#"{"roots":{"bookmark_bar":{"type":"folder","name":"bar","children":[{"type":"url","name":"X","url":"https://x.example/"}]}}}"#,
    )
    .unwrap();
    let themes = profile.join("AppData/Roaming/Microsoft/Windows/Themes");
    fs::create_dir_all(&themes).unwrap();
    fs::write(themes.join("TranscodedWallpaper"), b"\xff\xd8wallpaper").unwrap();
    let home = temp.path().join("home");
    fs::create_dir_all(&home).unwrap();
    let report = run_import(&root, "Pat", &["bookmarks".into(), "wallpaper".into()], &home).unwrap();
    assert_eq!(report.categories[0].copied_files, 1);
    let html = fs::read_to_string(home.join("Documents/Bookmarks/Chrome-bookmarks.html")).unwrap();
    assert!(html.contains("https://x.example/"));
    assert_eq!(report.categories[1].copied_files, 1);
    assert!(home.join("Pictures/windows-wallpaper.jpg").exists());
}
