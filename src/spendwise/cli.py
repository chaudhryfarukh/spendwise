import typer

from spendwise import __version__

app = typer.Typer(help="Track personal expenses from the command line.", no_args_is_help=True)


def _show_version(value: bool) -> None:
    if value:
        typer.echo(f"spendwise {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        False, "--version", callback=_show_version, is_eager=True, help="Show version and exit."
    ),
) -> None:
    """Track personal expenses from the command line."""
