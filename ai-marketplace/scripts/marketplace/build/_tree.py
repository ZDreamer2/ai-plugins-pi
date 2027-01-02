"""Materialize logical source copies and replace one host's output tree."""

from dataclasses import dataclass
import os
import re
from pathlib import Path
import shutil

from marketplace.source import (
    SourceInventory, is_authoring_path, plugin_root_of, resolve_resources,
)

from ._reports import AgyConstructReport, CodexConstructReport, PiConstructReport
from .rendering import render_file_result, validate_resource_links


_VCS_DIRS = {
    ".svn", "_svn", "CVS", "_darcs", ".arch-params", ".monotone", ".bzr",
    ".git", ".hg",
}


@dataclass(frozen=True)
class SourceEntry:
    path: Path
    relative: str
    directory: bool


def source_entries(
    source: Path, output: Path,
) -> tuple[tuple[SourceEntry, ...], tuple[Path, ...], frozenset[str]]:
    """Return logical copies, protected inputs and roots hidden by files lists."""
    entries: list[SourceEntry] = []
    hidden: set[str] = set()
    excluded_inputs: set[Path] = set()
    exclude_output = output.is_relative_to(source)

    def walk(logical: Path, ancestors: frozenset[Path]) -> None:
        folder, allowed = resolve_resources(source, logical, inputs=excluded_inputs)
        origin = folder.resolve(strict=True)
        if exclude_output and origin.is_relative_to(output):
            raise ValueError(f"Output '{output}' overlaps source input '{folder}'.")
        if origin in ancestors:
            raise ValueError(f"Directory symlink cycle at '{folder}'.")
        ancestors = ancestors | {origin}
        for path in folder.iterdir():
            relative = (logical / path.name).as_posix()
            resolved = path.resolve()
            if relative in {
                "@common", ".gitlab-ci.yml", ".gitlab", ".github", ".marketplace",
            }:
                # Shared roots, CI and build configuration are source-only.
                continue
            if exclude_output and (resolved == output or output in resolved.parents):
                # A file alias outside the logical output still exposes a source
                # input even though its canonical origin is excluded from copying.
                if (
                    path.is_symlink() and not path.is_dir()
                    and not path.is_relative_to(output)
                ):
                    excluded_inputs.add(path)
                continue
            directory = path.is_dir()
            if directory and path.name in _VCS_DIRS:
                continue
            if is_authoring_path(source, path, resolved):
                continue
            if allowed is not None and path.name not in allowed:
                # Build-only fragments remain inputs, never standalone renders.
                hidden.add(relative)
                excluded_inputs.add(path)
                continue
            if path.name != "ai-plugin.yml":
                entries.append(SourceEntry(path, relative, directory))
            if directory:
                walk(logical / path.name, ancestors)

    walk(Path(), frozenset())

    def order(entry: SourceEntry) -> tuple[bytes, bytes]:
        try:
            origin = entry.path.resolve(strict=True)
        except FileNotFoundError:
            origin = entry.path
        return os.fsencode(origin), os.fsencode(entry.relative)

    return tuple(sorted(entries, key=order)), tuple(excluded_inputs), frozenset(hidden)


def check_roam_discovery(
    inventory: SourceInventory, entries: tuple[SourceEntry, ...], published: frozenset[str],
) -> None:
    """Roam walks whole installed plugins, stopping at the first SKILL.md per branch."""
    candidates = {
        Path(entry.relative): entry.path for entry in entries
        if not entry.directory and Path(entry.relative).name == "SKILL.md"
    }
    for plugin in inventory.plugins:
        root = Path(plugin.root)
        expected = {root / skill / "SKILL.md" for skill in plugin.skills}
        missing = expected.difference(candidates)
        if missing:
            raise ValueError(f"Pi Roam skill '{min(missing)}' is missing from the output.")
        for path, source in candidates.items():
            if not path.is_relative_to(root):
                continue
            relative = path.relative_to(root)
            if any(part.startswith(".") or part == "node_modules" for part in relative.parts):
                if path in expected:
                    raise ValueError(f"Pi Roam cannot discover hidden skill '{path}'.")
                continue
            blocker = next((
                root / parent / "SKILL.md" for parent in relative.parents[1:]
                if root / parent / "SKILL.md" in candidates
            ), None)
            if blocker is not None:
                if path in expected:
                    raise ValueError(f"Pi Roam skill '{path}' is hidden by '{blocker}'.")
                continue
            if path in expected:
                continue
            # Shared workflows can be named SKILL.md without being skills.
            # Reserve a rendered description field for inventoried entry points.
            rendered = render_file_result(
                source.read_bytes().decode("utf-8", "surrogateescape"), path.as_posix(),
                "pi-roam", inventory, published=published,
            )
            if _has_roam_description_field(rendered.content):
                raise ValueError(f"Unexpected Pi Roam skill '{path}' outside the plugin inventory.")


def _has_roam_description_field(content: str) -> bool:
    # Roam reads top-level lines, not a full YAML mapping. Match its delimiters
    # even for files that would not pass the normal Pi skill parser.
    text = content.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    end = text.find("\n---", 3) if text.startswith("---") else -1
    return end >= 0 and re.search(r"^description:(?:[ \t]|$)", text[4:end], re.MULTILINE) is not None


def make_directory(path: Path) -> None:
    """Create normalized directories without following destination symlinks."""
    if path.is_symlink():
        raise ValueError(f"Output directory '{path}' is a symlink.")
    if path.is_dir():
        return
    if not path.parent.is_dir() or path.parent.is_symlink():
        make_directory(path.parent)
    path.mkdir(mode=0o755)
    path.chmod(0o755)


def write_bytes(path: Path, content: bytes, mode: int = 0o644) -> None:
    make_directory(path.parent)
    if path.is_symlink():
        path.unlink()
    if path.write_bytes(content) != len(content):
        raise OSError(f"Incomplete output write: '{path}'.")
    path.chmod(mode)


def replace_tree(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)
    make_directory(path)


def render_tree(
    inventory: SourceInventory, entries: tuple[SourceEntry, ...],
    tree: Path, host: str, dry_run: bool, readme: str | None = None,
    *, hidden: frozenset[str],
) -> tuple[
    int, tuple[str, ...],
    CodexConstructReport | PiConstructReport | AgyConstructReport | None,
]:
    report = (
        CodexConstructReport() if host == "codex"
        else PiConstructReport() if host == "pi"
        else PiConstructReport("Pi Roam") if host == "pi-roam"
        else AgyConstructReport() if host == "agy" else None
    )
    if not dry_run:
        replace_tree(tree)
    count = 0
    generated: list[str] = []
    published = frozenset(entry.relative for entry in entries if not entry.directory)
    for entry in entries:
        if readme is not None and entry.relative == "README.md":
            continue
        destination = tree / entry.relative
        if entry.directory:
            if not dry_run:
                make_directory(destination)
            continue
        count += 1
        if entry.relative.endswith(".md"):
            text = entry.path.read_bytes().decode("utf-8", "surrogateescape")
            result = render_file_result(text, entry.relative, host, inventory, published=published)
            if hidden:
                validate_resource_links(result.content, entry.relative, hidden)
            owner = plugin_root_of(inventory, str(Path(entry.relative).parent))
            if report is not None:
                report.add(entry.relative, owner, result.findings)
            for relative, content in result.extra_files.items():
                companion = Path(entry.relative).parent / relative
                if companion.as_posix() in published:
                    raise ValueError(
                        f"The Codex render generates '{companion.as_posix()}' "
                        f"from '{entry.relative}', but the source ships that file."
                    )
                generated.append(companion.as_posix())
                if not dry_run:
                    write_bytes(tree / companion, content.encode("utf-8", "surrogateescape"))
            if not dry_run:
                mode = 0o755 if os.access(entry.path, os.X_OK) else 0o644
                write_bytes(destination, result.content.encode("utf-8", "surrogateescape"), mode)
        elif not dry_run:
            make_directory(destination.parent)
            shutil.copyfile(entry.path, destination)
            destination.chmod(0o755 if os.access(entry.path, os.X_OK) else 0o644)
    if readme is not None:
        generated.append("README.md")
        if not dry_run:
            write_bytes(tree / "README.md", readme.encode("utf-8"))
    return count, tuple(generated), report
