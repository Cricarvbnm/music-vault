"""Build local Windows x64 portable ZIP and/or NSIS installer packages.

This script is intended for local self-builds. If you redistribute the generated
binaries, you are responsible for complying with AGPL-3.0-only and the licenses
of all bundled third-party components (Qt/PySide6, mutagen, CPython, NSIS, etc.).
"""

import argparse
import hashlib
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from pathlib import Path
from urllib.request import urlopen

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parents[1]
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text("utf8"))["project"]["version"]
PYTHON = "3.12"
NAME = f"MusicVault-{VERSION}-windows-x64"
DIST = ROOT / "dist"
NSIS_URL = "https://downloads.sourceforge.net/project/nsis/NSIS%203/3.13/nsis-3.13.zip"
NSIS_SHA256 = "ba63dffc4410ee89193e1cb5a41989991bd77c61068da17e3156d136b7b0b3d8"


def run(*args, **kwargs):
    return subprocess.run(args, check=True, cwd=ROOT, **kwargs)


def write_icon(output: Path) -> None:
    svg = QSvgRenderer(str(ROOT / "src/music_vault/ui/assets/vault.svg"))
    if not svg.isValid():
        raise ValueError("Invalid icon")
    sizes = (16, 24, 32, 48, 64, 128, 256)
    header = bytearray(struct.pack("<HHH", 0, 1, len(sizes)))
    data = bytearray()
    for size in sizes:
        image = QImage(size, size, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        svg.render(painter)
        painter.end()
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        if not image.save(buf, "PNG"):
            raise RuntimeError("PNG encoder unavailable")
        png = bytes(buf.data())
        header.extend(
            struct.pack(
                "<BBBBHHII",
                size % 256,
                size % 256,
                0,
                0,
                1,
                32,
                len(png),
                6 + 16 * len(sizes) + len(data),
            )
        )
        data.extend(png)
    output.write_bytes(header + data)


def build_launcher(folder: Path) -> None:
    work = folder.parent
    write_icon(work / "vault.ico")
    compiler = Path(os.environ["SYSTEMROOT"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    (work / "Version.cs").write_text(
        f'[assembly: System.Reflection.AssemblyFileVersion("{VERSION}")]\n', encoding="utf8"
    )
    subprocess.run(
        [
            compiler,
            "/nologo",
            "/target:winexe",
            "/platform:x64",
            "/codepage:65001",
            "/win32icon:vault.ico",
            "/reference:System.Windows.Forms.dll",
            f"/out:{folder / 'MusicVault.exe'}",
            ROOT / "packaging/Launcher.cs",
            "Version.cs",
        ],
        cwd=work,
        check=True,
    )


def build_installer(folder: Path) -> Path:
    work = folder.parent
    archive = ROOT / "build/nsis.zip"
    if not archive.exists():
        with urlopen(NSIS_URL, timeout=90) as source:
            data = source.read()
        if hashlib.sha256(data).hexdigest() != NSIS_SHA256:
            raise ValueError("Unexpected NSIS download")
        archive.write_bytes(data)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != NSIS_SHA256:
        raise ValueError("Unexpected NSIS compiler archive")
    with zipfile.ZipFile(archive) as z:
        z.extractall(work)
    # Uninstall only the files we ship, never recursively remove a user's folder.
    with (work / "remove-files.nsh").open("w", encoding="utf-8-sig") as script:
        for path in sorted(folder.rglob("*"), reverse=True):
            name = str(path.relative_to(folder)).replace("$", "$$")
            operation = "RMDir" if path.is_dir() else "Delete"
            print(f'{operation} "$INSTDIR\\{name}"', file=script)
    shutil.copyfile(ROOT / "packaging/setup.nsi", work / "setup.nsi")
    nsis = work / "nsis-3.13"
    subprocess.run(
        [nsis / "Bin/makensis.exe", "/V2", "/INPUTCHARSET", "UTF8", f"/DVERSION={VERSION}", "setup.nsi"],
        cwd=work,
        env=dict(os.environ, NSISDIR=str(nsis)),
        check=True,
    )
    return work / f"MusicVault-{VERSION}-setup-x64.exe"


def build(work: Path, target: str) -> list[Path]:
    folder = work / NAME
    folder.mkdir()
    runtime = folder / "runtime"
    install = ROOT / "build/portable-python"
    run("uv", "python", "install", PYTHON, "--no-bin", "--no-registry", "--install-dir", install)
    candidates = sorted(
        p for p in install.glob(f"cpython-{PYTHON}*-windows-x86_64-*") if (p / "python.exe").is_file()
    )
    if not candidates:
        raise RuntimeError(f"Installed Python {PYTHON} x64 runtime not found under {install}")
    source = candidates[-1]
    shutil.copytree(
        source, runtime, ignore=shutil.ignore_patterns("site-packages", "__pycache__", "Scripts", "*.pyc")
    )
    site = runtime / "Lib/site-packages"
    deps = work / "requirements.txt"
    run("uv", "export", "--locked", "--no-dev", "--no-emit-project", "-o", deps, stdout=subprocess.DEVNULL)
    run(
        "uv",
        "pip",
        "install",
        "--python",
        runtime / "python.exe",
        "--target",
        site,
        "--require-hashes",
        "--link-mode=copy",
        "--only-binary",
        ":all:",
        "--no-deps",
        "-r",
        deps,
    )
    # uv generates console wrappers with absolute build paths. We ship our own.
    if (site / "bin").exists():
        (site / "bin").rename(work / "unused-entrypoints")
    run("uv", "build", "--wheel", "--out-dir", work)
    with zipfile.ZipFile(next(work.glob("*.whl"))) as wheel:
        wheel.extractall(site)
    shutil.copyfile(ROOT / "LICENSE", folder / "LICENSE")
    build_launcher(folder)
    cli_wrapper = (
        "@echo off\n"
        "setlocal\n"
        'set "PYTHONHOME="\n'
        'set "PYTHONPATH="\n'
        'set "PYTHONNOUSERSITE=1"\n'
        '"%~dp0runtime\\python.exe" -I -B -m music_vault %*\n'
    )
    (folder / "music-vault-cli.cmd").write_text(cli_wrapper, encoding="ascii")

    DIST.mkdir(exist_ok=True)
    outputs: list[Path] = []
    if target in ("portable", "all"):
        archive = Path(shutil.make_archive(str(work / NAME), "zip", work, NAME))
        dest = DIST / archive.name
        shutil.copyfile(archive, dest)
        outputs.append(dest)
    if target in ("installer", "all"):
        setup = build_installer(folder)
        dest = DIST / setup.name
        shutil.copyfile(setup, dest)
        outputs.append(dest)
    return outputs


def main() -> None:
    parser = argparse.ArgumentParser(description="Build local Windows x64 packages.")
    parser.add_argument(
        "--target",
        choices=("portable", "installer", "all"),
        default="all",
        help="Package target to build (default: all).",
    )
    args = parser.parse_args()
    if sys.platform != "win32" or sys.maxsize <= 2**32:
        raise SystemExit("Use a Windows x64 environment")
    (ROOT / "build").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / "build") as tmp:
        outputs = build(Path(tmp), args.target)
    for path in outputs:
        print(path)


if __name__ == "__main__":
    main()
