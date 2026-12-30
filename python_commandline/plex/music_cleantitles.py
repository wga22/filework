"""
Author: Will Allen
Created: 2026-10-12
Revision date: 2026-12-30

Description:
    Clean noise labels from MP3 title tags and organize files into artist
    folders with consistent filenames. Reports and conflict files are written
    to LOG_DIR.

Usage:
    1. Set MUSIC_DIR and LOG_DIR below.
    2. Run `python plex\\music_cleantitles.py` (requires mutagen).
    3. Review the dry-run output and generated CSV logs.
    4. Set DRY_RUN to False to apply tag, file, and folder changes.

Safety:
    DRY_RUN defaults to True. Setting it to False modifies the music library
    and may move conflicting files into LOG_DIR.
"""

import csv
import os
import re
import shutil
import uuid
from datetime import datetime

from mutagen.easyid3 import EasyID3

# Set to False to write cleaned titles and reorganize the MP3 files.
DRY_RUN = True

# Directory containing your MP3s
MUSIC_DIR = "D:\\My Music\\Pop"  # Change this to your music directory
LOG_DIR = r"C:\work\music\utils\music_cleantitles"

timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
os.makedirs(LOG_DIR, exist_ok=True)
log_path = os.path.join(LOG_DIR, f"music_title_changes_{timestamp}.csv")
skipped_log_path = os.path.join(LOG_DIR, f"music_title_skipped_{timestamp}.csv")

# Pattern matches (remix), (radio edit), (ft. ...), (remaster...), (live), etc.
NOISE_PATTERN = re.compile(
    r"\s*[\(\[]\s*.*?\b(remix|mix|radio edit|edit|single version|feat\.?|ft\.?|featuring|remaster(?:ed)?)\b.*?[\)\]]",
    re.IGNORECASE,
)

# Captures remix/mix/version labels in filenames to preserve them during ID3 title collisions.
VERSION_SUFFIX_PATTERN = re.compile(
    r"[\(\[]\s*([^\)\]]*?\b(?:remix|mix|rework|dub|vip|radio edit|extended(?: mix| edit)?|edit|single version)\b[^\)\]]*?)\s*[\)\]]",
    re.IGNORECASE,
)

INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
CONFLICT_FILENAME_MARKERS = ("(1)", "remix", "feat")
WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    "CONIN$", "CONOUT$",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in range(1, 10)),
    *(f"COM{number}" for number in "¹²³"),
    *(f"LPT{number}" for number in "¹²³"),
}


def safe_path_component(value):
    component = INVALID_FILENAME_CHARS.sub("_", value).rstrip(" .")
    if not component:
        return "_"
    reserved_stem = component.split(".", 1)[0].rstrip(" .").upper()
    if reserved_stem in WINDOWS_RESERVED_NAMES:
        return f"_{component}"
    return component


def normalized_path(path):
    return os.path.normcase(os.path.abspath(path))


def matching_conflict_marker(path):
    filename = os.path.basename(path).casefold()
    return next(
        (marker for marker in CONFLICT_FILENAME_MARKERS if marker in filename),
        None,
    )


def unique_log_destination(path, reserved_destinations):
    filename = os.path.basename(path)
    stem, extension = os.path.splitext(filename)
    candidate = os.path.join(LOG_DIR, filename)
    suffix = 1
    while (
        os.path.exists(candidate)
        or normalized_path(candidate) in reserved_destinations
    ):
        candidate = os.path.join(LOG_DIR, f"{stem} (conflict {suffix}){extension}")
        suffix += 1
    reserved_destinations.add(normalized_path(candidate))
    return candidate


def extract_filename_version_suffix(file_path):
    """Return a clean '(...)' version suffix found in the filename stem, or ''."""
    stem = os.path.splitext(os.path.basename(file_path))[0]
    matches = VERSION_SUFFIX_PATTERN.findall(stem)
    if not matches:
        return ""
    label = matches[-1].strip()
    return f"({label})"


def rename_folder_case_safe(target_folder, dry_run=True):
    """
    On Windows, ensure an existing folder matches target_folder's exact casing
    (e.g., 'A-Ha' -> 'a-ha') using a two-step rename via a temp folder name.
    Returns (changed, old_folder_path).
    """
    parent_dir = os.path.dirname(target_folder)
    desired_name = os.path.basename(target_folder)
    if not os.path.isdir(parent_dir):
        return False, None

    actual_name = None
    for entry in os.listdir(parent_dir):
        if entry.lower() == desired_name.lower():
            full_entry = os.path.join(parent_dir, entry)
            if os.path.isdir(full_entry):
                actual_name = entry
                break

    if actual_name is None or actual_name == desired_name:
        return False, None

    actual_path = os.path.join(parent_dir, actual_name)
    print(f"Folder case rename: '{actual_path}' -> '{target_folder}'")
    if not dry_run:
        temp_name = f"__tmp_case_{uuid.uuid4().hex}__"
        temp_path = os.path.join(parent_dir, temp_name)
        os.rename(actual_path, temp_path)
        os.rename(temp_path, target_folder)
    return True, actual_path


def cleanup_empty_folders(root_dir, dry_run=True, planned_moves=None):
    """
    Remove empty subdirectories under root_dir (bottom-up).
    In dry-run mode, prints folders that are already empty or would become empty
    after planned_moves (list of (old_path, new_path) tuples).
    """
    root_norm = normalized_path(root_dir)

    if dry_run:
        removed_sources = {normalized_path(src) for src, _ in (planned_moves or [])}
        added_dirs = {
            normalized_path(os.path.dirname(dst)) for _, dst in (planned_moves or [])
        }
        would_remove = set()

        for current_root, dirs, files in os.walk(root_dir, topdown=False):
            current_norm = normalized_path(current_root)
            if current_norm == root_norm:
                continue

            # Ignore files that are planned to be moved out.
            remaining_files = [
                f for f in files
                if normalized_path(os.path.join(current_root, f)) not in removed_sources
            ]
            # Ignore child folders that would also be removed.
            remaining_dirs = [
                d for d in dirs
                if normalized_path(os.path.join(current_root, d)) not in would_remove
            ]
            if not remaining_files and not remaining_dirs and current_norm not in added_dirs:
                would_remove.add(current_norm)
                print(f"[DRY RUN] Would remove empty folder: {current_root}")

        if not would_remove:
            print("[DRY RUN] No empty folders to remove.")
        else:
            print(f"[DRY RUN] Total empty folders to remove: {len(would_remove)}")
        return

    removed_count = 0
    for current_root, dirs, files in os.walk(root_dir, topdown=False):
        if normalized_path(current_root) == root_norm:
            continue
        if not os.listdir(current_root):
            try:
                os.rmdir(current_root)
                print(f"Removed empty folder: {current_root}")
                removed_count += 1
            except OSError as e:
                print(f"Error removing empty folder {current_root}: {e}")

    print(f"Total empty folders removed: {removed_count}")


skipped_tracks = []
skipped_paths = set()


def record_skip(path, reason, artist="", title="", new_path="", status="Skipping"):
    norm = normalized_path(path)
    if norm in skipped_paths:
        for skipped_track in skipped_tracks:
            if normalized_path(skipped_track["old_path"]) == norm:
                if reason not in skipped_track["reason"]:
                    skipped_track["reason"] += f"; {reason}"
                if new_path and not skipped_track["new_path"]:
                    skipped_track["new_path"] = new_path
                break
        return
    skipped_paths.add(norm)
    skipped_tracks.append(
        {
            "old_path": path,
            "new_path": new_path,
            "artist": artist,
            "title": title,
            "reason": reason,
        }
    )
    print(f"{status} {path}: {reason}")


def relocate_conflict_file(path, new_path, artist, title, reason):
    record_skip(
        path,
        reason,
        artist=artist,
        title=title,
        new_path=new_path,
        status="Conflict resolution for",
    )
    print(f"{'[DRY RUN] Would move' if DRY_RUN else 'Moving'} {path} -> {new_path}")
    planned_moves.append((path, new_path))
    if DRY_RUN:
        return True

    try:
        if not os.path.isfile(path):
            raise FileNotFoundError(f"Source file does not exist: {path}")
        if os.path.exists(new_path):
            raise FileExistsError(f"Target file already exists: {new_path}")
        shutil.move(path, new_path)
        return True
    except (OSError, shutil.Error) as e:
        print(f"Error moving conflict file {path} to {new_path}: {e}")
        record_skip(
            path,
            f"Failed to move conflict file to log folder: {e}",
            artist=artist,
            title=title,
            new_path=new_path,
        )
        return False


tracks = []
artist_title_counts = {}
for root, _, files in os.walk(MUSIC_DIR):
    for file in files:
        if file.lower().endswith(".mp3"):
            path = os.path.join(root, file)
            try:
                audio = EasyID3(path)
                if "title" not in audio or "artist" not in audio:
                    record_skip(path, "Missing title or artist tag")
                    continue

                original_title = audio["title"][0].strip()
                artist = audio["artist"][0].strip()
                if not original_title or not artist:
                    record_skip(
                        path,
                        "Empty title or artist tag",
                        artist=artist,
                        title=original_title,
                    )
                    continue

                cleaned_title = NOISE_PATTERN.sub("", original_title).strip()
                if not cleaned_title:
                    cleaned_title = original_title

                artist_folder = os.path.join(MUSIC_DIR, safe_path_component(artist))
                count_key = (normalized_path(artist_folder), cleaned_title.lower())
                artist_title_counts[count_key] = (
                    artist_title_counts.get(count_key, 0) + 1
                )
                tracks.append(
                    {
                        "path": path,
                        "audio": audio,
                        "artist": artist,
                        "artist_folder": artist_folder,
                        "original_title": original_title,
                        "cleaned_title": cleaned_title,
                    }
                )
            except Exception as e:
                record_skip(path, f"Error reading tags: {e}")

plans = []
for track in tracks:
    original_title = track["original_title"]
    cleaned_title = track["cleaned_title"]
    final_title = cleaned_title

    count_key = (normalized_path(track["artist_folder"]), cleaned_title.lower())
    if artist_title_counts[count_key] > 1:
        filename_suffix = extract_filename_version_suffix(track["path"])
        if filename_suffix:
            candidate_title = f"{cleaned_title} {filename_suffix}".strip()
            final_title = candidate_title
        elif cleaned_title != original_title:
            final_title = original_title

    filename = (
        f"{safe_path_component(track['artist'])} - "
        f"{safe_path_component(final_title)}.mp3"
    )
    new_path = os.path.join(track["artist_folder"], filename)
    plans.append(
        {
            **track,
            "final_title": final_title,
            "new_path": new_path,
        }
    )

destination_counts = {}
plans_by_destination = {}
plans_by_source = {}
for plan in plans:
    key = normalized_path(plan["new_path"])
    destination_counts[key] = destination_counts.get(key, 0) + 1
    plans_by_destination.setdefault(key, []).append(plan)
    plans_by_source[normalized_path(plan["path"])] = plan

folder_case_renames_done = set()
planned_moves = []
reserved_conflict_destinations = set()
collision_relocations = {}
collision_reasons = {}
resolved_collision_destinations = set()
for destination_key, destination_plans in plans_by_destination.items():
    if len(destination_plans) != 2:
        if len(destination_plans) > 2:
            collision_reasons[destination_key] = (
                "More than two files target the same destination"
            )
        continue

    first, second = destination_plans
    try:
        first_size = os.path.getsize(first["path"])
        second_size = os.path.getsize(second["path"])
    except OSError as e:
        collision_reasons[destination_key] = f"Could not compare file sizes: {e}"
        continue

    if first_size == second_size:
        collision_reasons[destination_key] = (
            "Files targeting the same destination have equal sizes"
        )
        continue

    smaller = first if first_size < second_size else second
    marker = matching_conflict_marker(smaller["path"])
    if not marker:
        collision_reasons[destination_key] = (
            "Smaller file's source filename does not contain '(1)', 'remix', or 'feat'"
        )
        continue

    source_key = normalized_path(smaller["path"])
    conflict_path = unique_log_destination(
        smaller["path"],
        reserved_conflict_destinations,
    )
    collision_relocations[source_key] = (conflict_path, marker)
    resolved_collision_destinations.add(destination_key)

changeCount = 0
relocated_sources = set()

with open(log_path, "w", newline="", encoding="utf-8") as log_file:
    writer = csv.DictWriter(
        log_file,
        fieldnames=["old_path", "new_path", "old_title", "new_title"],
    )
    writer.writeheader()

    for plan in plans:
        path = plan["path"]
        new_path = plan["new_path"]
        target_folder = plan["artist_folder"]
        source_key = normalized_path(path)
        destination_key = normalized_path(new_path)
        same_path_ci = normalized_path(path) == normalized_path(new_path)

        if source_key in relocated_sources:
            continue

        relocation = collision_relocations.get(source_key)
        if relocation:
            conflict_path, marker = relocation
            reason = (
                f"Smaller destination-conflict file matched '{marker}' in its "
                "source filename; moved to the log folder"
            )
            if relocate_conflict_file(
                path,
                conflict_path,
                plan["artist"],
                plan["original_title"],
                reason,
            ):
                relocated_sources.add(source_key)
            continue

        if (
            destination_counts[destination_key] > 1
            and destination_key not in resolved_collision_destinations
        ):
            record_skip(
                path,
                collision_reasons.get(
                    destination_key,
                    "Multiple files would target the same destination",
                ),
                artist=plan["artist"],
                title=plan["original_title"],
                new_path=new_path,
            )
            continue
        if (
            os.path.exists(new_path)
            and not same_path_ci
            and normalized_path(new_path) not in relocated_sources
        ):
            existing_key = normalized_path(new_path)
            existing_plan = plans_by_source.get(existing_key)
            existing_relocation = collision_relocations.get(existing_key)
            if existing_relocation:
                conflict_path, marker = existing_relocation
                reason = (
                    f"Smaller destination-conflict file matched '{marker}' in "
                    "its source filename; moved to the log folder"
                )
                if relocate_conflict_file(
                    new_path,
                    conflict_path,
                    existing_plan["artist"],
                    existing_plan["original_title"],
                    reason,
                ):
                    relocated_sources.add(existing_key)
                else:
                    record_skip(
                        path,
                        "Could not clear the existing target file",
                        artist=plan["artist"],
                        title=plan["original_title"],
                        new_path=new_path,
                    )
                    continue
            elif not os.path.isfile(new_path):
                record_skip(
                    path,
                    "Target path exists but is not a regular file",
                    artist=plan["artist"],
                    title=plan["original_title"],
                    new_path=new_path,
                )
                continue
            else:
                try:
                    source_size = os.path.getsize(path)
                    target_size = os.path.getsize(new_path)
                except OSError as e:
                    record_skip(
                        path,
                        f"Could not compare file sizes: {e}",
                        artist=plan["artist"],
                        title=plan["original_title"],
                        new_path=new_path,
                    )
                    continue

                if source_size == target_size:
                    record_skip(
                        path,
                        "Source and existing target have equal sizes",
                        artist=plan["artist"],
                        title=plan["original_title"],
                        new_path=new_path,
                    )
                    continue

                smaller_path = path if source_size < target_size else new_path
                marker = matching_conflict_marker(smaller_path)
                if not marker:
                    record_skip(
                        path,
                        "Smaller file's source filename does not contain "
                        "'(1)', 'remix', or 'feat'",
                        artist=plan["artist"],
                        title=plan["original_title"],
                        new_path=new_path,
                    )
                    continue

                conflict_path = unique_log_destination(
                    smaller_path,
                    reserved_conflict_destinations,
                )
                if smaller_path == path:
                    moved = relocate_conflict_file(
                        path,
                        conflict_path,
                        plan["artist"],
                        plan["original_title"],
                        f"Smaller existing-target conflict file matched "
                        f"'{marker}' in its source filename; moved to the log folder",
                    )
                    if moved:
                        relocated_sources.add(source_key)
                    continue

                moved = relocate_conflict_file(
                    new_path,
                    conflict_path,
                    existing_plan["artist"] if existing_plan else "",
                    existing_plan["original_title"] if existing_plan else "",
                    f"Smaller existing target matched '{marker}' in its "
                    "source filename; moved to the log folder",
                )
                if not moved:
                    record_skip(
                        path,
                        "Could not clear the existing target file",
                        artist=plan["artist"],
                        title=plan["original_title"],
                        new_path=new_path,
                    )
                    continue
                if existing_plan:
                    relocated_sources.add(existing_key)

        title_changed = plan["final_title"] != plan["original_title"]
        path_changed = not same_path_ci
        case_only_path_change = same_path_ci and path != new_path
        folder_key = normalized_path(target_folder)

        folder_case_changed = False
        if folder_key not in folder_case_renames_done:
            folder_case_renames_done.add(folder_key)
            folder_case_changed, _ = rename_folder_case_safe(
                target_folder, dry_run=DRY_RUN
            )

        if not title_changed and not path_changed and not case_only_path_change and not folder_case_changed:
            continue

        if path_changed:
            planned_moves.append((path, new_path))

        writer.writerow(
            {
                "old_path": path,
                "new_path": new_path,
                "old_title": plan["original_title"],
                "new_title": plan["final_title"],
            }
        )
        print(f"'{path}' -> '{new_path}'")
        if title_changed:
            print(
                f"Title: '{plan['original_title']}' -> "
                f"'{plan['final_title']}'"
            )
        changeCount += 1

        if not DRY_RUN:
            try:
                if title_changed:
                    plan["audio"]["title"] = plan["final_title"]
                    plan["audio"].save()
                if path_changed:
                    os.makedirs(os.path.dirname(new_path), exist_ok=True)
                    current_source = path
                    if not os.path.exists(current_source):
                        rebased = os.path.join(target_folder, os.path.basename(path))
                        if os.path.exists(rebased):
                            current_source = rebased
                    if os.path.exists(new_path):
                        raise FileExistsError(
                            f"Target file already exists: {new_path}"
                        )
                    os.rename(current_source, new_path)
                elif case_only_path_change:
                    current_source = path
                    if not os.path.exists(current_source):
                        current_source = os.path.join(
                            target_folder, os.path.basename(path)
                        )
                    temp_file = os.path.join(
                        os.path.dirname(new_path),
                        f"__tmp_case_{uuid.uuid4().hex}.mp3",
                    )
                    os.rename(current_source, temp_file)
                    os.rename(temp_file, new_path)
            except Exception as e:
                record_skip(
                    path,
                    f"Error applying planned changes: {e}",
                    artist=plan["artist"],
                    title=plan["original_title"],
                    new_path=new_path,
                )

with open(skipped_log_path, "w", newline="", encoding="utf-8") as skipped_file:
    writer = csv.DictWriter(
        skipped_file,
        fieldnames=["old_path", "new_path", "artist", "title", "reason"],
    )
    writer.writeheader()
    writer.writerows(skipped_tracks)

# Remove empty folders after moves (or print what would be removed in dry-run mode).
cleanup_empty_folders(MUSIC_DIR, dry_run=DRY_RUN, planned_moves=planned_moves)

print(f"Total files planned: {changeCount}")
print(f"Change log: {log_path}")
print(f"Skipped songs log: {skipped_log_path}")