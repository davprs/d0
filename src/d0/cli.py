# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Thin Typer interface; all policy and generation behavior lives in the core."""

from pathlib import Path
from typing import Annotated, NoReturn

import typer

from d0 import __version__
from d0.catalog import Release
from d0.errors import D0Error
from d0.generator import generate_project, normalize_profile

app = typer.Typer(
    name="d0",
    help="Generate deterministic core fixture repositories from strict d0.yaml profiles.",
    no_args_is_help=True,
    add_completion=False,
)


def _fail(error: D0Error) -> NoReturn:
    typer.secho(f"error: {error}", err=True, fg=typer.colors.RED)
    raise typer.Exit(code=2)


def _version(value: bool) -> None:
    if value:
        typer.echo(f"d0 {__version__} (unsupported development build)")
        raise typer.Exit


@app.callback()
def root(
    version: Annotated[
        bool,
        typer.Option("--version", callback=_version, is_eager=True, help="Show the version."),
    ] = False,
) -> None:
    """Run the d0 development generator."""


@app.command()
def normalize(
    profile: Annotated[Path, typer.Argument(help="Path to a strict d0.yaml Project Profile.")],
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write canonical YAML here instead of stdout."),
    ] = None,
) -> None:
    """Resolve features and print the canonical generation input."""
    try:
        normalized = normalize_profile(profile)
    except D0Error as error:
        _fail(error)
    content = normalized.to_yaml()
    if output is None:
        typer.echo(content, nl=False)
        return
    try:
        output.write_text(content, encoding="utf-8")
    except OSError as error:
        _fail(D0Error(f"Cannot write normalized profile '{output}': {error.strerror}"))


@app.command()
def generate(
    profile: Annotated[Path, typer.Argument(help="Path to a strict d0.yaml Project Profile.")],
    destination: Annotated[Path, typer.Argument(help="Absent or empty output directory.")],
) -> None:
    """Generate core fixture source atomically; no application modules are included."""
    try:
        result = generate_project(profile, destination)
    except D0Error as error:
        _fail(error)
    typer.echo(f"Generated {len(result.files)} core fixture files in {destination}")


@app.command("catalog")
def show_catalog() -> None:
    """List the modules and exact release coordinates bundled with this CLI."""
    try:
        release = Release.bundled()
    except D0Error as error:
        _fail(error)
    typer.echo(f"release: {release.catalog.release}")
    typer.echo(f"pack format: {release.catalog.pack_format}")
    for name in sorted(release.packs):
        pack = release.packs[name]
        group = f" (variant: {pack.variant_group})" if pack.variant_group else ""
        typer.echo(f"{name}{group}")


def main() -> None:
    """Console-script entry point."""
    app()
