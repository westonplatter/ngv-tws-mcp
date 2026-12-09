"""Quick compile/import checker for validating Python modules.

Usage:
    uv run python scripts/check.py                            # check every ngv_tws_mcp module
    uv run python scripts/check.py ngv_tws_mcp.contracts      # check one module
    uv run python scripts/check.py ngv_tws_mcp.config ngv_tws_mcp.greeks
"""

import importlib
import pkgutil

import typer

PACKAGE = "ngv_tws_mcp"

app = typer.Typer(help="Validate that Python modules compile and import successfully.")


def discover_modules(package_name: str = PACKAGE) -> list[str]:
    """Walk the package tree and return all importable module paths."""
    package = importlib.import_module(package_name)
    modules = [package_name]
    if hasattr(package, "__path__"):
        for info in pkgutil.walk_packages(package.__path__, prefix=f"{package_name}."):
            modules.append(info.name)
    return sorted(modules)


def check_module(module: str) -> bool:
    """Try to import a single module. Returns True on success."""
    try:
        importlib.import_module(module)
        typer.echo(f"  OK    {module}")
        return True
    except Exception as e:
        typer.echo(f"  FAIL  {module}: {e}")
        return False


@app.command()
def main(
    modules: list[str] = typer.Argument(  # noqa: B008
        default=None,
        help=f"Module paths to check (e.g. {PACKAGE}.config). Omit to check every module.",
    ),
) -> None:
    """Import one or more Python modules to verify they compile and run."""
    targets = modules if modules else discover_modules()

    passed = 0
    failed = 0
    for mod in targets:
        if check_module(mod):
            passed += 1
        else:
            failed += 1

    typer.echo("")
    typer.echo(f"Results: {passed} passed, {failed} failed out of {passed + failed} modules")

    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    app()
