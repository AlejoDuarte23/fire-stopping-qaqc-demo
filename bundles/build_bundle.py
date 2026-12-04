"""Build FirestopDA.dll and package FirestopDA.bundle.zip for APS Design Automation.

python build_bundle.py            # Release build + zip
Layout inside the zip (what Design Automation expects):
    FirestopDA.bundle/PackageContents.xml
    FirestopDA.bundle/Contents/FirestopDA.addin
    FirestopDA.bundle/Contents/FirestopDA.dll
RevitAPI.dll and DesignAutomationBridge.dll are provided by the engine and are not packaged.
"""
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROJECT = ROOT / "src" / "FirestopDA" / "FirestopDA.csproj"
BIN = ROOT / "src" / "FirestopDA" / "bin" / "Release"
NAME = "FirestopDA.bundle"


def main():
    subprocess.run(["dotnet", "build", str(PROJECT), "-c", "Release", "-nologo", "-v", "q"], check=True)
    staging = ROOT / NAME
    if staging.exists():
        shutil.rmtree(staging)
    (staging / "Contents").mkdir(parents=True)
    shutil.copy2(ROOT / "manifests" / "PackageContents.xml", staging / "PackageContents.xml")
    shutil.copy2(ROOT / "manifests" / "FirestopDA.addin", staging / "Contents" / "FirestopDA.addin")
    shutil.copy2(BIN / "FirestopDA.dll", staging / "Contents" / "FirestopDA.dll")
    zip_path = ROOT / (NAME + ".zip")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(staging.rglob("*")):
            zf.write(f, f.relative_to(ROOT).as_posix())
    print("Bundle: %s (%.0f KB)" % (zip_path, zip_path.stat().st_size / 1024))
    with zipfile.ZipFile(zip_path) as zf:
        for n in zf.namelist():
            print("  " + n)
    return zip_path


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
