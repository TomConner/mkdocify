from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from .indexer import EXCLUDE_FILES, MkDocsPaths, generate_nav_and_docs, load_mkdocs_paths


WATCH_EVENT_TYPES = {"created", "deleted", "modified", "moved"}


def is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def path_has_hidden_part(path: Path) -> bool:
    return any(part.startswith(".") for part in path.parts)


def is_ignored_source_path(path: Path) -> bool:
    return (
        path_has_hidden_part(path)
        or path.name in EXCLUDE_FILES
        or path.name.startswith("~$")
    )


@dataclass(frozen=True)
class WatchPaths:
    archive_root: Path
    docs_dir: Path
    site_dir: Path
    mkdocs_yml: Path

    @classmethod
    def from_mkdocs_paths(cls, paths: MkDocsPaths) -> "WatchPaths":
        return cls(
            archive_root=paths.archive_root.resolve(),
            docs_dir=paths.docs_dir.resolve(),
            site_dir=paths.site_dir.resolve(),
            mkdocs_yml=paths.mkdocs_yml.resolve(),
        )


class RebuildEventHandler(FileSystemEventHandler):
    def __init__(self, watch_paths: WatchPaths) -> None:
        self.watch_paths = watch_paths
        self._lock = Lock()
        self._last_change_at: float | None = None
        self._changed_paths: set[str] = set()

    def on_any_event(self, event: FileSystemEvent) -> None:
        if event.event_type not in WATCH_EVENT_TYPES:
            return

        with self._lock:
            changed = False
            for raw_path in self.iter_event_paths(event):
                if self.should_trigger(raw_path):
                    self._changed_paths.add(str(raw_path))
                    changed = True
            if not changed:
                return
            self._last_change_at = time.monotonic()

    def iter_event_paths(self, event: FileSystemEvent) -> list[Path]:
        raw_paths = [getattr(event, "src_path", None), getattr(event, "dest_path", None)]
        result: list[Path] = []
        for raw in raw_paths:
            if not raw:
                continue
            result.append(Path(raw).resolve(strict=False))
        return result

    def should_trigger(self, path: Path) -> bool:
        if not is_relative_to(path, self.watch_paths.archive_root):
            return False
        if path == self.watch_paths.mkdocs_yml:
            return False
        if is_relative_to(path, self.watch_paths.docs_dir):
            return False
        if is_relative_to(path, self.watch_paths.site_dir):
            return False
        if is_ignored_source_path(path.relative_to(self.watch_paths.archive_root)):
            return False
        return True

    def consume_if_quiet(self, debounce_seconds: float) -> list[str] | None:
        with self._lock:
            if self._last_change_at is None:
                return None
            if time.monotonic() - self._last_change_at < debounce_seconds:
                return None
            paths = sorted(self._changed_paths)
            self._last_change_at = None
            self._changed_paths.clear()
            return paths


def format_changed_paths(paths: list[str], archive_root: Path, limit: int = 3) -> str:
    display_paths = []
    for raw in paths[:limit]:
        path = Path(raw)
        try:
            display_paths.append(path.relative_to(archive_root).as_posix())
        except ValueError:
            display_paths.append(path.as_posix())
    suffix = "" if len(paths) <= limit else f" (+{len(paths) - limit} more)"
    return ", ".join(display_paths) + suffix


def run_build(site_root: Path, reason: str) -> None:
    started = time.monotonic()
    print(f"[mkdocify] Rebuilding ({reason})")
    generate_nav_and_docs(site_root)
    duration = time.monotonic() - started
    print(f"[mkdocify] Build finished in {duration:.1f}s")


def watch_and_build(
    site_root: Path,
    debounce_seconds: float = 1.0,
    poll_interval: float = 0.25,
) -> None:
    site_root = site_root.resolve()
    watch_paths = WatchPaths.from_mkdocs_paths(load_mkdocs_paths(site_root))

    event_handler = RebuildEventHandler(watch_paths)
    observer = Observer()
    observer.schedule(event_handler, str(watch_paths.archive_root), recursive=True)
    observer.start()

    try:
        print(f"[mkdocify] Watching {watch_paths.archive_root}")
        try:
            run_build(site_root, "initial build")
        except Exception as exc:
            print(f"[mkdocify] Initial build failed: {exc}")
        while True:
            changed_paths = event_handler.consume_if_quiet(debounce_seconds)
            if changed_paths:
                reason = format_changed_paths(changed_paths, watch_paths.archive_root)
                try:
                    run_build(site_root, reason)
                except Exception as exc:
                    print(f"[mkdocify] Build failed: {exc}")
            time.sleep(poll_interval)
    except KeyboardInterrupt:
        print("[mkdocify] Watch stopped")
    finally:
        observer.stop()
        observer.join()
