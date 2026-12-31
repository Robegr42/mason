"""Single-turn CLI entry point for Mason's Lingo conversation service."""
import asyncio
from pathlib import Path

import typer


def chat(
    model_path: str = typer.Argument(..., help="Local Transformers directory or api:PROFILE."),
    prompt: str = typer.Argument(..., help="Message to send."),
    system: str | None = typer.Option(None, help="Literal system instruction."),
    device: str = typer.Option("auto", help="auto, cuda or cpu"),
    max_new_tokens: int = typer.Option(1024, min=1, max=8192),
    allow_api: bool = typer.Option(False, "--allow-api", help="Send prompt and system to the selected API."),
    use_template: bool = typer.Option(True, help="Use the model chat template."),
):
    """Send a message through Lingo. API use requires an explicit profile and --allow-api."""
    from .chat_profiles import select_profile
    try:
        profile = select_profile(model_path, allow_api)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from None
    if profile and (device != "auto" or not use_template):
        raise typer.BadParameter("Device and chat template options apply only to local models")
    if not profile and not Path(model_path).is_dir():
        raise typer.BadParameter("A local model directory is required")

    async def run():
        from .conversation import open_conversation
        async with open_conversation(model_path, system or "Eres un asistente útil.",
                                     emit=lambda _: None, device=device, profile=profile,
                                     max_new_tokens=max_new_tokens, use_template=use_template) as app:
            return await app.chat(prompt)

    try:
        reply = asyncio.run(run())
        typer.echo(reply.content)
    except Exception as exc:
        hint = "Check API profile and credentials." if profile else "Check model and chat template."
        typer.echo(f"Conversation failed ({type(exc).__name__}). {hint}", err=True)
        raise typer.Exit(1) from None
