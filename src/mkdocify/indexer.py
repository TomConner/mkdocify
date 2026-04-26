"""Generate MkDocs pages and navigation for a financial records archive.

It's designed for use with an archive that collects tax forms, tax returns, 
bank statements, credit card statements, and other sensitive financial
records.

The indexer/generator mirrors the doc archive without modifying it.
- It does not move or edit original archive files.
- It creates rebuildable pages under docs/ (or configured docs_dir).
- It replicates the directory structure of the archive under docs/ and creates symbolic links 
  to original documents.
- It updates the generated nav block in mkdocs.yml.
"""

from __future__ import annotations

import csv
import html
import json
import os
import posixpath
import re
import shutil
import sys
import time
import textwrap
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable
from xml.etree import ElementTree as ET

import yaml

EXCLUDE_FILES = {
    ".gitignore",
    "AGENTS.md",
    "mkdocs.yml",
    "requirements.txt",
    "pyproject.toml",
}

TEXT_EXTS = {".md", ".txt"}
PDF_EXTS = {".pdf"}
SHEET_EXTS = {".csv", ".tsv", ".xlsx", ".xls", ".gsheet"}
GOOGLE_EXTS = {".gdoc", ".gsheet"}


@dataclass
class FilePage:
    source: Path
    rel_source: Path
    title: str
    page_rel: Path
    docs_dir: Path
    asset_rel: Path | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class MkDocsPaths:
    mkdocs_yml: Path
    docs_dir: Path
    site_dir: Path
    archive_root: Path


def resolve_config_path(base_dir: Path, configured: str | None, default: str) -> Path:
    value = Path(configured) if configured else Path(default)
    if not value.is_absolute():
        value = (base_dir / value).resolve()
    return value


def load_mkdocs_paths(site_root: Path) -> MkDocsPaths:
    mkdocs_yml = site_root / "mkdocs.yml"
    config = yaml.safe_load(mkdocs_yml.read_text(encoding="utf-8")) or {}
    base_dir = mkdocs_yml.parent.resolve()
    docs_dir = resolve_config_path(base_dir, config.get("docs_dir"), "docs")
    site_dir = resolve_config_path(base_dir, config.get("site_dir"), "site")

    extra = config.get("extra") or {}
    archive_location = extra.get("archive_location")
    if not archive_location:
        raise RuntimeError("mkdocs.yml is missing extra.archive_location")
    archive_root = resolve_config_path(base_dir, archive_location, str(site_root))
    if not archive_root.is_dir():
        raise RuntimeError(f"Archive root is not a directory: {archive_root}")

    return MkDocsPaths(
        mkdocs_yml=mkdocs_yml,
        docs_dir=docs_dir,
        site_dir=site_dir,
        archive_root=archive_root,
    )


def display_path(path: Path, base_dir: Path) -> str:
    try:
        return rel_posix(path.relative_to(base_dir))
    except ValueError:
        return str(path)


def rel_posix(path: Path) -> str:
    return path.as_posix()


def natural_key(value: str) -> list[object]:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", value)]


def clean_title_from_name(path: Path) -> str:
    stem = path.stem
    stem = re.sub(r"[_]+", " ", stem)
    stem = re.sub(r"\s*[-]\s*", " - ", stem)
    stem = re.sub(r"\s+", " ", stem).strip()
    stem = stem.replace("  ", " ")
    if not stem:
        stem = path.name

    words = []
    preserve = {
        "irs",
        "pdf",
        "csv",
        "w2",
        "w-2",
        "1099",
        "1098",
        "1095",
        "1099-int",
        "1099-k",
        "1099-r",
        "licsw",
        "ira",
        "llc",
        "ma",
        "ct",
    }
    for word in stem.split(" "):
        normalized = word.lower().strip(",")
        if normalized in preserve or re.search(r"\d", word):
            words.append(word.upper() if normalized in {"irs", "pdf", "csv", "licsw", "ira", "llc", "ma", "ct"} else word)
        elif word in {"-", "&"}:
            words.append(word)
        else:
            words.append(word[:1].upper() + word[1:])
    title = " ".join(words)
    return shorten_title(title)


def shorten_title(title: str, limit: int = 80) -> str:
    title = re.sub(r"\s+", " ", title).strip(" -")
    if len(title) <= limit:
        return title
    return title[: limit - 1].rstrip(" -") + "..."


def read_text(path: Path, limit: int | None = None) -> str:
    data = path.read_bytes()
    if limit is not None:
        data = data[:limit]
    for encoding in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def markdown_title(path: Path) -> str | None:
    try:
        text = read_text(path, 65536)
    except OSError:
        return None

    front = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    if front:
        match = re.search(r"^title:\s*[\"']?(.+?)[\"']?\s*$", front.group(1), re.M)
        if match:
            return shorten_title(match.group(1))

    for line in text.splitlines():
        match = re.match(r"^#\s+(.+?)\s*$", line)
        if match:
            return shorten_title(strip_markdown(match.group(1)))
    return None


def strip_markdown(value: str) -> str:
    value = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", value)
    value = re.sub(r"[*_`#]+", "", value)
    return value.strip()


def pdf_title(path: Path) -> str | None:
    try:
        from pypdf import PdfReader  # type: ignore
    except Exception:
        return None

    try:
        reader = PdfReader(str(path))
        meta_title = None
        if reader.metadata:
            meta_title = reader.metadata.title
        if meta_title:
            cleaned = shorten_title(str(meta_title))
            if cleaned and cleaned.lower() not in {"untitled", "document"}:
                return cleaned
    except Exception:
        return None
    return None


def title_for(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".md":
        return markdown_title(path) or clean_title_from_name(path)
    if ext == ".pdf":
        return pdf_title(path) or clean_title_from_name(path)
    return clean_title_from_name(path)


def should_skip_dir(path: Path) -> bool:
    return path.name.startswith(".")


def should_skip_file(path: Path) -> bool:
    return (
        path.name.startswith(".")
        or path.name in EXCLUDE_FILES
        or path.name.startswith("~$")
    )


def ensure_clean_docs_dir(docs_dir: Path,
                          assets: Path,
                          styles: Path) -> None:
    if docs_dir.exists():
        shutil.rmtree(docs_dir, onexc=handle_remove_readonly)
    assets.mkdir(parents=True, exist_ok=True)
    styles.mkdir(parents=True, exist_ok=True)
    (styles / "archive.css").write_text(
        textwrap.dedent(
            """
            .archive-meta {
              color: var(--md-default-fg-color--light);
              font-size: 0.85rem;
              margin: 0.25rem 0 1rem;
            }

            .archive-table {
              width: 100%;
              border-collapse: collapse;
              font-size: 0.82rem;
            }

            .archive-table th,
            .archive-table td {
              border: 1px solid var(--md-default-fg-color--lightest);
              padding: 0.35rem 0.45rem;
              vertical-align: top;
            }

            .archive-table th {
              background: var(--md-code-bg-color);
              text-align: left;
            }

            .pdf-preview {
              width: 100%;
              min-height: 75vh;
              border: 1px solid var(--md-default-fg-color--lightest);
            }
            """
        ).strip()
        + "\n",
        encoding="utf-8",
    )


def handle_remove_readonly(function, path, exc_info) -> None:
    """Retry generated-file cleanup when Windows marks copied files read-only."""
    last_error: BaseException | None = exc_info if isinstance(exc_info, BaseException) else None
    for _ in range(6):
        try:
            os.chmod(path, 0o700)
            function(path)
            return
        except Exception as exc:
            last_error = exc
            time.sleep(0.5)
    if last_error:
        raise last_error
    raise RuntimeError(f"Could not remove generated path: {path}") from None


def copy_asset(source: Path, rel_source: Path, docs_dir: Path, warnings: list[str]) -> Path | None:
    asset_rel = Path("assets") / rel_source
    target = docs_dir / asset_rel
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copy2(source, target)
        return asset_rel
    except OSError as exc:
        warnings.append(f"Could not copy source asset: {exc}")
        return None


def page_for_source(rel_source: Path) -> Path:
    if rel_source.suffix.lower() == ".md":
        return rel_source
    return Path(str(rel_source) + ".md")


def relative_link(from_page: Path, to_path: Path) -> str:
    start = rel_posix(from_page.parent)
    target = rel_posix(to_path)
    if start == ".":
        return target
    return posixpath.relpath(target, start)


def write_page(path: Path, docs_dir: Path, text: str) -> None:
    target = docs_dir / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")


def front_matter(title: str) -> str:
    escaped = title.replace('"', '\\"')
    return f'---\ntitle: "{escaped}"\n---\n\n'


def generate_markdown_page(file_page: FilePage) -> None:
    source_text = read_text(file_page.source)
    body = source_text
    if source_text.startswith("---"):
        body = source_text
    else:
        body = front_matter(file_page.title) + source_text

    source_note = (
        f'\n\n---\n\n<div class="archive-meta">Source file: '
        f'<code>{html.escape(rel_posix(file_page.rel_source))}</code></div>\n'
    )
    write_page(file_page.page_rel, file_page.docs_dir, body.rstrip() + source_note)


def generate_pdf_page(file_page: FilePage) -> None:
    asset_link = relative_link(file_page.page_rel, file_page.asset_rel) if file_page.asset_rel else None
    lines = [front_matter(file_page.title), f"# {file_page.title}\n"]
    lines.append(f'<div class="archive-meta">Source file: <code>{html.escape(rel_posix(file_page.rel_source))}</code></div>\n')
    if asset_link:
        lines.append(f"[Open or download the PDF]({asset_link})\n")
        lines.append(f'<iframe class="pdf-preview" src="{html.escape(asset_link)}"></iframe>\n')
    add_warnings(lines, file_page)
    write_page(file_page.page_rel, file_page.docs_dir, "\n".join(lines))


def generate_google_page(file_page: FilePage) -> None:
    pointer = {}
    try:
        pointer = json.loads(read_text(file_page.source))
    except Exception:
        pass

    url = pointer.get("url") or pointer.get("doc_url") or pointer.get("sheet_url")
    asset_link = relative_link(file_page.page_rel, file_page.asset_rel) if file_page.asset_rel else None
    lines = [front_matter(file_page.title), f"# {file_page.title}\n"]
    lines.append(f'<div class="archive-meta">Source file: <code>{html.escape(rel_posix(file_page.rel_source))}</code></div>\n')
    if url:
        lines.append(f"[Open the Google file]({url})\n")
    if asset_link:
        lines.append(f"[Download the local pointer file]({asset_link})\n")
    lines.append(
        "This generated page links to the Google Drive item recorded by the local pointer file. "
        "A future build step can export the document or sheet when Google credentials are available.\n"
    )
    add_warnings(lines, file_page)
    write_page(file_page.page_rel, file_page.docs_dir, "\n".join(lines))


def generate_spreadsheet_page(file_page: FilePage) -> None:
    asset_link = relative_link(file_page.page_rel, file_page.asset_rel) if file_page.asset_rel else None
    ext = file_page.source.suffix.lower()
    lines = [front_matter(file_page.title), f"# {file_page.title}\n"]
    lines.append(f'<div class="archive-meta">Source file: <code>{html.escape(rel_posix(file_page.rel_source))}</code></div>\n')
    if asset_link:
        lines.append(f"[Download the original spreadsheet]({asset_link})\n")

    if ext in {".csv", ".tsv"}:
        lines.extend(csv_preview(file_page.source, delimiter="\t" if ext == ".tsv" else ","))
    elif ext == ".xlsx":
        lines.extend(xlsx_preview(file_page.source))
    elif ext == ".xls":
        lines.append("Preview generation for legacy `.xls` files is not enabled yet. The original file is available for download.\n")
    elif ext == ".gsheet":
        lines.append("This Google Sheets pointer is linked above. Export can be added when Google credentials are available.\n")

    add_warnings(lines, file_page)
    write_page(file_page.page_rel, file_page.docs_dir, "\n".join(lines))


def generate_generic_page(file_page: FilePage) -> None:
    asset_link = relative_link(file_page.page_rel, file_page.asset_rel) if file_page.asset_rel else None
    lines = [front_matter(file_page.title), f"# {file_page.title}\n"]
    lines.append(f'<div class="archive-meta">Source file: <code>{html.escape(rel_posix(file_page.rel_source))}</code></div>\n')
    if asset_link:
        lines.append(f"[Download the original file]({asset_link})\n")
    add_warnings(lines, file_page)
    write_page(file_page.page_rel, file_page.docs_dir, "\n".join(lines))


def add_warnings(lines: list[str], file_page: FilePage) -> None:
    for warning in file_page.warnings:
        lines.append(f"> Build note: {warning}\n")


def csv_preview(path: Path, delimiter: str) -> list[str]:
    try:
        text = read_text(path)
        rows = list(csv.reader(text.splitlines(), delimiter=delimiter))
    except Exception as exc:
        return [f"Could not generate a table preview: `{html.escape(str(exc))}`\n"]
    return table_preview(rows, "Preview")


def table_preview(rows: list[list[object]], heading: str, max_rows: int = 100, max_cols: int = 12) -> list[str]:
    if not rows:
        return [f"## {heading}\n\nNo rows found.\n"]

    trimmed = [list(row[:max_cols]) for row in rows[:max_rows]]
    width = max((len(row) for row in trimmed), default=0)
    if width == 0:
        return [f"## {heading}\n\nNo visible cells found.\n"]
    for row in trimmed:
        row.extend([""] * (width - len(row)))

    lines = [f"## {heading}\n", '<table class="archive-table">']
    header, body = trimmed[0], trimmed[1:]
    lines.append("<thead><tr>" + "".join(f"<th>{html.escape(str(cell))}</th>" for cell in header) + "</tr></thead>")
    lines.append("<tbody>")
    for row in body:
        lines.append("<tr>" + "".join(f"<td>{html.escape(str(cell))}</td>" for cell in row) + "</tr>")
    lines.append("</tbody></table>\n")
    if len(rows) > max_rows:
        lines.append(f"\nPreview limited to the first {max_rows} rows.\n")
    return lines


def xlsx_preview(path: Path) -> list[str]:
    try:
        sheets = read_xlsx_sheets(path)
    except Exception as exc:
        return [f"Could not generate workbook preview: `{html.escape(str(exc))}`\n"]

    lines: list[str] = []
    if not sheets:
        return ["No sheets found in workbook.\n"]
    for name, rows in sheets[:10]:
        lines.extend(table_preview(rows, f"Sheet: {name}", max_rows=80, max_cols=12))
    if len(sheets) > 10:
        lines.append("\nPreview limited to the first 10 sheets.\n")
    return lines


def read_xlsx_sheets(path: Path) -> list[tuple[str, list[list[str]]]]:
    ns_main = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    ns_rel = {"r": "http://schemas.openxmlformats.org/package/2006/relationships"}
    ns_doc_rel = {"rel": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}

    with zipfile.ZipFile(path) as zf:
        shared = read_shared_strings(zf)
        workbook = ET.fromstring(zf.read("xl/workbook.xml"))
        rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        rel_map = {
            rel.attrib["Id"]: "xl/" + rel.attrib["Target"].lstrip("/")
            for rel in rels.findall("r:Relationship", ns_rel)
        }

        result: list[tuple[str, list[list[str]]]] = []
        for sheet in workbook.findall("m:sheets/m:sheet", ns_main):
            name = sheet.attrib.get("name", "Sheet")
            rel_id = sheet.attrib.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
            if not rel_id or rel_id not in rel_map:
                continue
            sheet_path = rel_map[rel_id]
            rows = read_xlsx_sheet(zf, sheet_path, shared)
            result.append((name, rows))
        return result


def read_shared_strings(zf: zipfile.ZipFile) -> list[str]:
    try:
        root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
    except KeyError:
        return []
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    values = []
    for item in root.findall("m:si", ns):
        texts = [node.text or "" for node in item.findall(".//m:t", ns)]
        values.append("".join(texts))
    return values


def read_xlsx_sheet(zf: zipfile.ZipFile, sheet_path: str, shared: list[str]) -> list[list[str]]:
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    root = ET.fromstring(zf.read(sheet_path))
    rows: list[list[str]] = []
    max_row = 80
    max_col = 12
    for row_node in root.findall("m:sheetData/m:row", ns):
        row_index = len(rows)
        if row_index >= max_row:
            break
        row: list[str] = [""] * max_col
        for cell in row_node.findall("m:c", ns):
            ref = cell.attrib.get("r", "")
            col_index = column_index(ref)
            if col_index is None or col_index >= max_col:
                continue
            row[col_index] = xlsx_cell_value(cell, shared, ns)
        rows.append(row)

    while rows and all(cell == "" for cell in rows[-1]):
        rows.pop()
    return rows


def column_index(cell_ref: str) -> int | None:
    match = re.match(r"([A-Z]+)", cell_ref)
    if not match:
        return None
    index = 0
    for char in match.group(1):
        index = index * 26 + (ord(char) - ord("A") + 1)
    return index - 1


def xlsx_cell_value(cell: ET.Element, shared: list[str], ns: dict[str, str]) -> str:
    cell_type = cell.attrib.get("t")
    if cell_type == "inlineStr":
        texts = [node.text or "" for node in cell.findall(".//m:t", ns)]
        return "".join(texts)
    value_node = cell.find("m:v", ns)
    if value_node is None or value_node.text is None:
        return ""
    value = value_node.text
    if cell_type == "s":
        try:
            return shared[int(value)]
        except Exception:
            return value
    return value


def generate_file_page(source: Path, archive_root: Path, docs_dir: Path) -> FilePage:
    rel_source = source.relative_to(archive_root)
    title = title_for(source)
    page_rel = page_for_source(rel_source)
    warnings: list[str] = []
    asset_rel = None
    if source.suffix.lower() != ".md":
        asset_rel = copy_asset(source, rel_source, docs_dir, warnings)
    file_page = FilePage(source, rel_source, title, page_rel, docs_dir, asset_rel, warnings)

    ext = source.suffix.lower()
    if ext == ".md":
        generate_markdown_page(file_page)
    elif ext in PDF_EXTS:
        generate_pdf_page(file_page)
    elif ext in GOOGLE_EXTS:
        generate_google_page(file_page)
    elif ext in SHEET_EXTS:
        generate_spreadsheet_page(file_page)
    else:
        generate_generic_page(file_page)
    return file_page


def iter_source_dirs(path: Path) -> Iterable[Path]:
    return sorted(
        [item for item in path.iterdir() if item.is_dir() and not should_skip_dir(item)],
        key=lambda p: natural_key(p.name),
    )


def iter_source_files(path: Path) -> Iterable[Path]:
    return sorted(
        [item for item in path.iterdir() if item.is_file() and not should_skip_file(item)],
        key=lambda p: natural_key(p.name),
    )


def directory_title(path: Path, archive_root: Path) -> str:
    if path == archive_root:
        return "Income Tax Archive"
    return clean_title_from_name(path)


def generate_directory(archive_root: Path, docs_dir: Path, path: Path) -> list[object] | dict[str, list[object]]:
    rel_dir = path.relative_to(archive_root) if path != archive_root else Path(".")
    page_rel = Path("index.md") if path == archive_root else rel_dir / "index.md"
    child_dirs = list(iter_source_dirs(path))
    child_files = list(iter_source_files(path))

    file_pages = [generate_file_page(file_path, archive_root, docs_dir) for file_path in child_files]
    child_nav_entries = [generate_directory(archive_root, docs_dir, child) for child in child_dirs]

    write_directory_index(archive_root, docs_dir, path, page_rel, child_dirs, file_pages)

    if path == archive_root:
        nav: list[object] = [{"Home": "index.md"}]
        nav.extend(child_nav_entries)
        nav.extend({page.title: rel_posix(page.page_rel)} for page in file_pages)
        return nav

    entries: list[object] = [{"Overview": rel_posix(page_rel)}]
    entries.extend(child_nav_entries)
    entries.extend({page.title: rel_posix(page.page_rel)} for page in file_pages)
    return {directory_title(path, archive_root): entries}


def write_directory_index(
    archive_root: Path,
    docs_dir: Path,
    path: Path,
    page_rel: Path,
    child_dirs: list[Path],
    file_pages: list[FilePage],
) -> None:
    title = directory_title(path, archive_root)
    rel_dir = "." if path == archive_root else rel_posix(path.relative_to(archive_root))
    lines = [front_matter(title), f"# {title}\n"]
    lines.append(f'<div class="archive-meta">Archive path: <code>{html.escape(rel_dir)}</code></div>\n')

    if path == archive_root:
        lines.append(
            "This is a generated local static index for the income-tax archive. "
            "Original files are preserved in their existing folders.\n"
        )

    if child_dirs:
        lines.append("## Folders\n")
        for child in child_dirs:
            link = relative_link(page_rel, (child.relative_to(archive_root) / "index.md"))
            lines.append(f"- [{directory_title(child, archive_root)}]({link})")
        lines.append("")

    if file_pages:
        lines.append("## Files\n")
        lines.append("| Title | File | Type |")
        lines.append("|---|---|---|")
        for page in file_pages:
            link = relative_link(page_rel, page.page_rel)
            file_type = page.rel_source.suffix.lower().lstrip(".") or "file"
            lines.append(
                f"| [{escape_table(page.title)}]({link}) | `{escape_table(page.rel_source.name)}` | {escape_table(file_type)} |"
            )
        lines.append("")

    if not child_dirs and not file_pages:
        lines.append("No files found in this folder.\n")

    write_page(page_rel, docs_dir, "\n".join(lines))


def escape_table(value: str) -> str:
    return value.replace("|", "\\|")


def yaml_nav(nav: list[object]) -> str:
    lines: list[str] = []
    for item in nav:
        write_nav_item(lines, item, indent=2)
    return "\n".join(lines)


def write_nav_item(lines: list[str], item: object, indent: int) -> None:
    prefix = " " * indent
    if isinstance(item, dict):
        for key, value in item.items():
            safe_key = yaml_quote(str(key))
            if isinstance(value, list):
                lines.append(f"{prefix}- {safe_key}:")
                for child in value:
                    write_nav_item(lines, child, indent + 2)
            else:
                lines.append(f"{prefix}- {safe_key}: {yaml_quote(str(value))}")
    else:
        raise TypeError(f"Unsupported nav item: {item!r}")


def yaml_quote(value: str) -> str:
    if " " in value:
        return json.dumps(value)
    if re.match(r"^[A-Za-z0-9_./&(),:+-]+$", value):
        return value
    return json.dumps(value)


def update_mkdocs_nav(mkdocs_yml: Path, nav: list[object]) -> None:
    text = mkdocs_yml.read_text(encoding="utf-8")
    start = "  # BEGIN GENERATED NAV"
    end = "  # END GENERATED NAV"
    before, rest = text.split(start, 1)
    _, after = rest.split(end, 1)
    generated = start + "\n" + yaml_nav(nav) + "\n" + end
    mkdocs_yml.write_text(before + generated + after, encoding="utf-8", newline="\n")


def generate_nav_and_docs(site_root: Path) -> int:
    paths = load_mkdocs_paths(site_root)
    mkdocs_yml = paths.mkdocs_yml
    docs_dir = paths.docs_dir
    archive_root = paths.archive_root

    assets = docs_dir / "assets"
    styles = docs_dir / "stylesheets"

    ensure_clean_docs_dir(docs_dir, assets, styles)
    nav = generate_directory(archive_root, docs_dir, archive_root)
    if not isinstance(nav, list):
        raise RuntimeError("Root navigation generation failed")
    update_mkdocs_nav(mkdocs_yml, nav)
    print(f"Generated {display_path(docs_dir, site_root.resolve())} and updated {mkdocs_yml.name}")
    return 0
