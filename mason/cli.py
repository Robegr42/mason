import typer
from typing import Optional

from mason import __version__
from mason.merge import merge
from mason.chat import chat
from pathlib import Path
from typing_extensions import Annotated


# Initialize the Typer app
app = typer.Typer(
    help="Mason: Model Adaptation & Synthetic Optimization eNgine",
    no_args_is_help=True
)


def version_callback(value: bool):
    """
    Callback function to handle the --version flag.
    """
    if value:
        typer.echo(f"Mason CLI Version: {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Optional[bool] = typer.Option(
        None,
        "--version",
        "-v",
        help="Show the application's version and exit.",
        callback=version_callback,
        is_eager=True,
    )
):
    """
    Mason CLI entry point.
    """
    pass


app.command(name="merge")(merge)
app.command(name="chat")(chat)
@app.command(name="export")
def convert_to_gguf(
    model_dir: Annotated[Path, typer.Argument(help="Directory containing the Hugging Face model", exists=True, file_okay=False, resolve_path=True)],
    output_path: Annotated[Path, typer.Argument(help="Path to save the output GGUF file", resolve_path=True)],
):
    from mason.convert import convert_to_gguf as convert
    return convert(model_dir, output_path)

from mason.constitution.governance.cli import constitution_app
app.add_typer(constitution_app, name="constitution")


if __name__ == "__main__":
    app()