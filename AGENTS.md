# Mkdocify Mkdocs site generator

- keep mkdocify working as documented in README.md
- if code and README conflict, ask for guidance on how to resolve

## Mirroring rules

- Do not move, modify, or rename documents in the original archive
- Do not publish the generated site to GitHub pages or any public host.
- Do not add analytics, remote fonts, or external CDN dependencies.
- Prefer generated wrapper pages and generated navigation over editing original files.
- Existing Markdown files may be copied into `site-src/` with generated front matter, but do not rewrite the originals unless explicitly requested.
- PDF, spreadsheet, Google Doc, and Google Sheet files should remain downloadable from their original archive paths through generated asset copies.

## Title Rules

Mkdocify should generate a concise title. Prefer, in order:

1. Existing Markdown heading or front matter title.
2. PDF metadata title when it is short and meaningful.
3. Spreadsheet sheet/workbook hints.
4. Google pointer filename or exported title if available.
5. A cleaned-up version of the filename.

Keep titles readable and short enough for navigation.

## Developing

* Dependencies: Python, mkdocs-material
* Build and packaging: uv

### Running Locally

Install `mkdocify` with `--editable` to allow code edits without reinstalling.
```sh
uv build
uv install --editable .
```

### Packaging and Publishing

```sh
uv build
uv version --bump .....
uv publish
```

