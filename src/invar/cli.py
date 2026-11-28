"""Typer + Rich CLI for invar formal verification."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table

from invar import __version__
from invar.backends.lean_backend import LeanBackend
from invar.backends.z3_backend import Z3Backend
from invar.engine import VerificationEngine
from invar.exporter import export_pytest_file
from invar.models import FunctionSpec, VerificationResult, VerificationStatus
from invar.parser import parse_file

app = typer.Typer(
    name="invar",
    help="AI-assisted formal verification CLI for critical Python business, security, and financial logic.",
    add_completion=False,
)
console = Console()


@app.callback()
def main() -> None:
    """invar - Prove invariants or surface exact counterexamples with Z3 and Gemini."""


@app.command("version")
def version_cmd() -> None:
    """Print the installed invar version."""
    console.print(f"invar {__version__}")


def _render_result(result: VerificationResult, *, show_proof: bool) -> None:
    status_style = {
        VerificationStatus.PROVED: "[bold green]PROVED[/bold green]",
        VerificationStatus.DISPROVED: "[bold red]DISPROVED[/bold red]",
        VerificationStatus.ERROR: "[bold yellow]ERROR[/bold yellow]",
    }[result.status]

    table = Table(show_header=False, box=None, padding=(0, 1))
    table.add_row("Function", f"[bold]{result.func_name}[/bold]")
    table.add_row("Status", status_style)
    table.add_row("Backend", result.backend)
    table.add_row("Attempts", str(result.attempts))
    table.add_row(
        "Tokens",
        f"{result.token_usage.total_tokens} "
        f"(prompt={result.token_usage.prompt_tokens}, completion={result.token_usage.completion_tokens})",
    )

    if result.status == VerificationStatus.DISPROVED:
        table.add_row("Violated", result.violated_invariant or "Invariant violated")
        for idx, call in enumerate(result.calls):
            formatted_inputs = ", ".join(
                f"{k}={v.value!r}" for k, v in call.inputs.items()
            )
            table.add_row(f"Counterexample #{idx + 1}", formatted_inputs)
            if result.sanity_check and idx < len(result.sanity_check.actual_outputs):
                table.add_row(
                    f"Python Output #{idx + 1}",
                    repr(result.sanity_check.actual_outputs[idx]),
                )
        if result.sanity_check:
            badge = (
                "[green]CONFIRMED on real Python function[/green]"
                if result.sanity_check.confirmed
                else "[red]UNCONFIRMED[/red]"
            )
            table.add_row("Sanity Check", badge)
    elif result.status == VerificationStatus.ERROR:
        table.add_row("Error", result.error_message or "Unknown verification failure.")

    border_style = {
        VerificationStatus.PROVED: "green",
        VerificationStatus.DISPROVED: "red",
        VerificationStatus.ERROR: "yellow",
    }[result.status]
    console.print(Panel(table, title=f"invar: {result.func_name}", border_style=border_style))

    if show_proof and result.proof_script:
        console.print(
            Panel(
                Syntax(result.proof_script, "python", line_numbers=True, word_wrap=True),
                title=f"Generated Z3 Formalization ({result.func_name})",
                border_style="cyan",
            )
        )


@app.command("check")
def check(
    file: Path = typer.Argument(..., help="Path to the Python file to verify."),
    func: Optional[str] = typer.Option(
        None, "--func", "-f", help="Specific function name to verify."
    ),
    spec: Optional[Path] = typer.Option(
        None, "--spec", "-s", help="Optional YAML spec file with preconditions and invariants."
    ),
    model: Optional[str] = typer.Option(
        None, "--model", "-m", help="Gemini model ID (defaults to gemini-4-neon)."
    ),
    backend: str = typer.Option(
        "z3", "--backend", "-b", help="Formal verifier backend: z3 (v1) or lean (v2 stub)."
    ),
    export_pytest: bool = typer.Option(
        False,
        "--export-pytest",
        "-e",
        help="Write failing pytest counterexample tests for disproved functions.",
    ),
    export_path: Path = typer.Option(
        Path("tests/test_invar_counterexamples.py"),
        "--export-path",
        "-o",
        help="Output path used when --export-pytest is enabled.",
    ),
    show_proof: bool = typer.Option(
        False, "--show-proof", help="Print the generated Z3 Python proof script."
    ),
    timeout: float = typer.Option(
        15.0, "--timeout", help="Subprocess execution timeout in seconds."
    ),
    max_retries: int = typer.Option(
        4, "--max-retries", help="Maximum self-healing repair attempts."
    ),
) -> None:
    """Formally verify Python functions against docstring or YAML invariants."""
    backend_norm = backend.strip().lower()
    if backend_norm == "lean":
        try:
            LeanBackend().verify("", [])
        except NotImplementedError as exc:
            console.print(f"[yellow]{exc}[/yellow]")
            raise typer.Exit(code=2)
    elif backend_norm != "z3":
        console.print(f"[red]Unsupported backend '{backend}'. Choose 'z3' or 'lean'.[/red]")
        raise typer.Exit(code=2)

    try:
        specs: list[FunctionSpec] = parse_file(file, func_name=func, spec_path=spec)
    except Exception as exc:
        console.print(f"[red]Input/Parser Error:[/red] {exc}")
        raise typer.Exit(code=2)

    z3_backend = Z3Backend(model=model, timeout=timeout, max_retries=max_retries)
    engine = VerificationEngine(backend=z3_backend, max_retries=max_retries)

    paired_results: list[tuple[FunctionSpec, VerificationResult]] = []
    for target_spec in specs:
        result = engine.verify_spec(target_spec)
        paired_results.append((target_spec, result))
        _render_result(result, show_proof=show_proof)

    disproved_items = [
        (s, r) for s, r in paired_results if r.status == VerificationStatus.DISPROVED
    ]
    error_items = [
        (s, r) for s, r in paired_results if r.status == VerificationStatus.ERROR
    ]

    if export_pytest and disproved_items:
        written_path = export_pytest_file(disproved_items, export_path)
        console.print(
            f"[bold cyan]Exported failing pytest counterexamples to:[/bold cyan] {written_path}"
        )

    if error_items:
        raise typer.Exit(code=2)
    if disproved_items:
        raise typer.Exit(code=1)
    raise typer.Exit(code=0)
