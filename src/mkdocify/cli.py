from pathlib import Path
from importlib.resources import files

import click
from jinja2 import Template
from prompt_toolkit import prompt
from prompt_toolkit.completion import PathCompleter
from prompt_toolkit.document import Document
from prompt_toolkit.validation import ValidationError, Validator
from .indexer import generate_nav_and_docs


def prompt_for_directory(text: str) -> str:
    completer = PathCompleter(expanduser=True, only_directories=True)

    class DirectoryValidator(Validator):
        def validate(self, document: Document) -> None:
            candidate = Path(document.text).expanduser()
            if not candidate.is_dir():
                raise ValidationError(message="Enter an existing directory")

    try:
        value = prompt(
            f"{text}: ",
            completer=completer,
            complete_while_typing=True,
            validator=DirectoryValidator(),
            validate_while_typing=False,
        )
    except (EOFError, KeyboardInterrupt) as exc:
        raise click.Abort() from exc

    return str(Path(value).expanduser().resolve())


@click.group()
def main():
    """mkdocify - generate MkDocs sites from document archives."""


@main.command()
def init():
    """Initialize a new mkdocify project."""
    data = {}

    archive_location = prompt_for_directory("Enter the archive location")
    
    # Prompt the user for the archive name and location.
    archive_name = click.prompt("Enter the archive name")
    data["archive_name"] = archive_name
    data["archive_location"] = archive_location

    template_path = files("mkdocify").joinpath("templates", "mkdocs.yml")
    template = Template(template_path.read_text(encoding="utf-8"))
    rendered = template.render(**data)
    Path("mkdocs.yml").write_text(rendered, encoding="utf-8")


@main.command()
def build():
    """Build the MkDocs site index."""
    generate_nav_and_docs(Path('.'))


@main.command()
@click.option(
    "--debounce",
    default=1.0,
    show_default=True,
    type=float,
    help="Seconds to wait after the last file change before rebuilding.",
)
def watch(debounce: float):
    """Watch the archive and rebuild the MkDocs site index."""
    from .watcher import watch_and_build

    watch_and_build(Path("."), debounce_seconds=debounce)
