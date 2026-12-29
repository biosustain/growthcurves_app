"""Build the static website that runs AutoGrowth in the browser (stlite/Pyodide)."""

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path

from build import EXAMPLES, HERE, ROOT

STLITE_VERSION = "1.14.0"  # ships its own Streamlit (1.65.0) and Pyodide versions
STLITE_URL = f"https://cdn.jsdelivr.net/npm/@stlite/browser@{STLITE_VERSION}/build"
# Packages added as wheels without their dependency lists: PyPI has no wheel of
# growthcurves, and pyod requires numba, which has no browser build (see web/numba.py).
WHEELS = ["growthcurves==0.10.0", "pyod==3.6.7"]
# Hence everything they and the app need is listed here. Pyodide has its own versions
# of the compiled packages.
REQUIREMENTS = [
    "joblib",
    "matplotlib",
    "numpy",
    "pandas",
    "scikit-learn",
    "scipy",
    "openpyxl==3.1.5",
    "plotly==7.1.0",
    "xlrd==2.0.2",
]


def build_wheels(uv, output, version):
    """Write wheels of WHEELS and of growthcurve_app, without dependency lists."""

    def run(*args, **kwargs):
        subprocess.run([str(arg) for arg in args], check=True, **kwargs)

    output.mkdir()
    with tempfile.TemporaryDirectory(prefix="autogrowth-web-") as temp:
        temp = Path(temp)
        # Copy the sources, so that no build folder is left in the repository.
        package = temp / "growthcurve_app"
        shutil.copytree(
            ROOT / "src/growthcurve_app",
            package / "src/growthcurve_app",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        for name in ("pyproject.toml", "README.md", "LICENSE"):
            shutil.copy2(ROOT / name, package / name)
        wheels = temp / "wheels"
        run(uv, "tool", "run", "pip", "wheel", "--no-deps", "-w", wheels, *WHEELS)
        run(
            *(uv, "build", "--wheel", "--out-dir", wheels, package),
            env={**os.environ, "SETUPTOOLS_SCM_PRETEND_VERSION": version},
        )
        for number, wheel in enumerate(sorted(wheels.glob("*.whl"))):
            unpacked = temp / str(number)
            run(uv, "tool", "run", "wheel", "unpack", "--dest", unpacked, wheel)
            (metadata,) = unpacked.glob("*/*.dist-info/METADATA")
            lines = metadata.read_text(encoding="utf-8").splitlines(keepends=True)
            metadata.write_text(
                "".join(x for x in lines if not x.startswith("Requires-Dist:")),
                encoding="utf-8",
            )
            (folder,) = unpacked.iterdir()
            run(uv, "tool", "run", "wheel", "pack", "--dest-dir", output, folder)


def app_files():
    """Files the app reads, relative to the repository root."""
    app = ROOT / "AutoGrowth"
    files = [
        *app.glob("*.py"),
        app / "VERSION",
        app / "logo.svg",
        *(app / "markdowns").iterdir(),
        *(app / "data" / name for name in EXAMPLES),
        *(ROOT / "info_plots").glob("*.png"),
    ]
    return sorted(path.relative_to(ROOT).as_posix() for path in files)


def streamlit_config():
    """The app's config.toml in the flat form stlite expects."""
    config = tomllib.loads((ROOT / "AutoGrowth/.streamlit/config.toml").read_text())
    flat = {
        f"{section}.{key}": value
        for section, values in config.items()
        for key, value in values.items()
    }
    return {"client.toolbarMode": "viewer", **flat}  # hides the Deploy button


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new folder")
    parser.add_argument("--uv", default="uv")
    args = parser.parse_args()
    site = args.output.resolve()
    if site.exists():
        parser.error(f"Output already exists: {site}")

    web = site / "autogrowth"
    web.mkdir(parents=True)
    shutil.copy2(ROOT / "docs/index.html", site / "index.html")
    shutil.copy2(HERE / "web/404.html", site / "404.html")
    page = (HERE / "web/index.html").read_text(encoding="utf-8")
    (web / "index.html").write_text(
        page.replace("@STLITE@", STLITE_URL), encoding="utf-8"
    )

    files = app_files()
    for name in files:
        destination = web / "files" / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, destination)

    # Next to the app's scripts, which Streamlit adds to the import path.
    shutil.copy2(HERE / "web/numba.py", web / "files/AutoGrowth/numba.py")
    files.append("AutoGrowth/numba.py")

    version = (ROOT / "AutoGrowth/VERSION").read_text().strip()
    build_wheels(args.uv, web / "wheels", version)
    options = {
        "entrypoint": "AutoGrowth/app.py",
        "files": files,
        "wheels": sorted(path.name for path in (web / "wheels").iterdir()),
        "requirements": REQUIREMENTS,
        "streamlitConfig": streamlit_config(),
    }
    (web / "app.json").write_text(json.dumps(options, indent=2))
    print(f"Built {site}")


if __name__ == "__main__":
    main()
