# Mkdocify Mkdocs site generator

This is a tool to create and synchronize a mkdocs static site as a mirror of 
a private document archive containing such as income tax records and bank and
credit card statements. It keeps existing year-based file and folder 
organization intact. 

## Installation

Use pip or uv to install `mkdocs` and `mkdocify`.

### Install with pip
```sh
pip install mkdocs mkdocify
```
### Install with uv
```sh
uv tool install mkdocs --with mkdocs-material
uv tool install mkdocify
```

`uv tool install mkdocs mkdocify` is not sufficient. `uv` installs those as
separate tool environments, so the `mkdocs` executable will not see the
`mkdocs-material` theme that is installed as a dependency of `mkdocify`.

If `mkdocs build` or `mkdocs serve` fails with `Unrecognised theme name:
'material'`, reinstall the `mkdocs` tool with the theme in the same
environment:

```sh
uv tool install --reinstall mkdocs --with mkdocs-material
```

## Usage

### Create a site

```sh
mkdir myarchive
cd myarchive
mkdocify init # prompts for name and archive location
mkdocify build
```

### Rebuild the site

Run after adding, removing, or renaming archive files:

```sh
mkdocify build
mkdocs build
```

### Serve the site with live updates
```sh
mkdocify watch
```

In another terminal:

```sh
mkdocs serve
```

## How it works

`mkdocify init` creates a site sets up mirroring 

* prompts the user for an `archive_location`, the root directory of the 
  existing document archive
* prompts the user for an `archive_name`
* creates a `mkdocs.yml` config file 

    ```yml
    site_name: {{ archive_name }} Document Archive
    site_description: Local static archive for {{ archive_name }} documents.
    docs_dir: docs
    site_dir: site

    extra:
      archive_location: {{ archive_location }}

    ...

    nav:
      # BEGIN GENERATED NAV
      # END GENERATED NAV
    ```

`mkdocify build` mirrors the document archive into the mkdocs site inputs 
and configuration

* removes any previous generated site input files or navigation config
* generates site input files in `docs_dir` from files and directories 
  under `archive_location`
* generates navigation config under `nav:` between the `BEGIN` and `END`
  comments

`mkdocs build` builds the site
- Built HTML output lives in `site_dir`

`mkdocs serve` serves the site locally
- updates via `mkdocify build` appear in browser

`mkdocify watch` rebuilds the generated docs and nav whenever files under
`extra.archive_location` change.

## Docker Compose live updates

Run the watcher and MkDocs dev server together:

```sh
docker compose up --build
```

The compose file defaults to serving `sites/it-archive` and publishing MkDocs
on port `8000`. Override these environment variables as needed:

```sh
MKDOCIFY_SITE_DIR=/workspace/sites/it-archive
MKDOCIFY_ARCHIVE_DIR=/mnt/c/Users/tomco/OneDrive/IncomeTax
```

`MKDOCIFY_ARCHIVE_DIR` should match the absolute path used in
`extra.archive_location` so the same archive path is mounted inside the
container.

## Mkdocify assumes this site is private and can run offline.

- Site does not need to be published to GitHub pages or any public host.
- Mkdocify does not add analytics, remote fonts, or external CDN dependencies.

## Mkdocify build does not alter the archive

- Where possible, generated wrapper pages and generated navigation are used 
  rather than editing original files.
- Existing Markdown files may be copied into `docs_dir` with generated front 
  matter.
- PDF, spreadsheet, Google Doc, and Google Sheet files should remain downloadable from their original archive paths through generated asset copies.

## Mkdocify Title Philosophy

Each generated page should have a concise title. Prefer, in order:

1. Existing Markdown heading or front matter title.
2. PDF metadata title when it is short and meaningful.
3. Spreadsheet sheet/workbook hints.
4. Google pointer filename or exported title if available.
5. A cleaned-up version of the filename.

Keep titles readable and short enough for navigation.
