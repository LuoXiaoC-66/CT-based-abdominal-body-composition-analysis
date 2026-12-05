# -*- coding: utf-8 -*-
"""Build the Windows x64 portable release."""
import argparse
import hashlib
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
PACKAGING = ROOT / "packaging"
DEFAULT_MODELS = Path(r"F:\Medical\Python\AI-2D\models")
DEFAULT_RUNTIME = Path(r"F:\Medical\Python\AI\dist\AutoSegment\runtime")
VERSION = "2.1.0"
PACKAGE_NAME = f"CTBodyComposition-v{VERSION}-Windows-x64"


def log(message):
    print(message, flush=True)


def copy_tree(source: Path, destination: Path, ignore_cache=True):
    if not source.is_dir():
        raise FileNotFoundError(source)

    def ignored(directory, names):
        excluded = set()
        if ignore_cache:
            excluded.update(name for name in names if name == "__pycache__")
        excluded.update(name for name in names if name.endswith((".pyc", ".pyo")))
        return excluded

    shutil.copytree(source, destination, dirs_exist_ok=True, ignore=ignored)


def prepare_icon():
    subprocess.run(
        [sys.executable, str(PACKAGING / "make_icon.py")],
        check=True,
        cwd=ROOT,
    )


def run_pyinstaller():
    build_dir = ROOT / "build" / "windows"
    dist_dir = ROOT / "dist" / "windows"
    if build_dir.exists():
        shutil.rmtree(build_dir)
    if dist_dir.exists():
        shutil.rmtree(dist_dir)

    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(build_dir),
        str(PACKAGING / "AutoSegment.spec"),
    ]
    log("Running PyInstaller...")
    subprocess.run(command, check=True, cwd=ROOT)
    app_dir = dist_dir / "AutoSegment"
    if not (app_dir / "AutoSegment.exe").exists():
        raise RuntimeError("PyInstaller did not generate AutoSegment.exe")
    return app_dir


def stage_release(app_dir: Path, models_root: Path, runtime_root: Path):
    # Use a short path for staging to avoid Windows legacy MAX_PATH failures.
    stage_root = ROOT.parent / "_AutoSegmentRelease" / PACKAGE_NAME
    if stage_root.exists():
        shutil.rmtree(stage_root)
    stage_root.mkdir(parents=True)

    log("Copying PyInstaller application...")
    copy_tree(app_dir, stage_root)

    log("Copying application source used by the nnUNet subprocess...")
    copy_tree(ROOT / "app", stage_root / "app")

    log("Copying models...")
    body_model = models_root / "Dataset002_Body" / "nnUNetTrainer__nnUNetPlans__2d"
    muscle_model = models_root / "Dataset001_Musule" / "nnUNetTrainer__nnUNetPlans__2d"
    copy_tree(body_model, stage_root / "models" / body_model.parent.name / body_model.name)
    copy_tree(muscle_model, stage_root / "models" / muscle_model.parent.name / muscle_model.name)

    log("Copying embedded Python runtime...")
    copy_tree(runtime_root, stage_root / "runtime")

    shutil.copy2(PACKAGING / "使用说明.txt", stage_root / "使用说明.txt")
    shutil.copy2(ROOT / "README.md", stage_root / "README.md")
    shutil.copy2(ROOT / "LICENSE", stage_root / "LICENSE")
    return stage_root


def zip_release(stage_root: Path):
    archive = ROOT / "dist" / "release" / f"{PACKAGE_NAME}.zip"
    archive.parent.mkdir(parents=True, exist_ok=True)
    if archive.exists():
        archive.unlink()
    log(f"Creating {archive.name} ...")
    with zipfile.ZipFile(
        archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True
    ) as handle:
        for path in sorted(stage_root.rglob("*")):
            if not path.is_file():
                continue
            arcname = Path(PACKAGE_NAME) / path.relative_to(stage_root)
            # Model checkpoints are already compressed ZIP/pickle data. Compressing
            # runtime DLLs and libraries substantially reduces the release size.
            compression = (
                zipfile.ZIP_STORED
                if path.suffix.lower() == ".pth"
                else zipfile.ZIP_DEFLATED
            )
            handle.write(path, arcname.as_posix(), compress_type=compression)

    digest = hashlib.sha256()
    with archive.open("rb") as handle:
        for block in iter(lambda: handle.read(8 * 1024 * 1024), b""):
            digest.update(block)
    checksum = digest.hexdigest()
    (archive.parent / f"{archive.name}.sha256").write_text(
        f"{checksum}  {archive.name}\n", encoding="ascii"
    )
    log(f"Release: {archive}")
    log(f"SHA256: {checksum}")
    log(f"Size: {archive.stat().st_size / (1024 ** 3):.2f} GiB")
    return archive


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--models-root", type=Path, default=DEFAULT_MODELS)
    parser.add_argument("--runtime-root", type=Path, default=DEFAULT_RUNTIME)
    parser.add_argument("--skip-zip", action="store_true")
    args = parser.parse_args()

    prepare_icon()
    app_dir = run_pyinstaller()
    stage_root = stage_release(app_dir, args.models_root, args.runtime_root)
    log(f"Staged release: {stage_root}")
    if not args.skip_zip:
        zip_release(stage_root)


if __name__ == "__main__":
    main()
