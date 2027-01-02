"""After Build-Studio.cmd, run python tools/package_studio.py PATH_TO_SB16remote.exe."""
from hashlib import sha256
from pathlib import Path
import argparse
import zipfile

ROOT = Path(__file__).resolve().parents[1]


PRESET_FILES = ("default.json", "gentle.json", "radio.json",
                "small_speaker.json", "drunken_scream.json")


def preset_files(archive):
    result = {}
    for name in PRESET_FILES:
        entry = "ui\\factory_presets\\" + name
        source = (ROOT / "ui" / "factory_presets" / name).read_bytes()
        if entry not in archive.toc or archive.extract(entry) != source:
            raise ValueError(f"Missing or different embedded preset: {name}")
        result["SB16-presets/" + name] = source
    return result


def package(exe):
    from PyInstaller.archive.readers import CArchiveReader
    if exe.name != "SB16remote.exe":
        raise ValueError("Expected SB16remote.exe")
    archive = CArchiveReader(str(exe))
    modules = set(archive.open_embedded_archive("PYZ.pyz").toc)
    unwanted = sorted(m for m in modules if m.split(".")[0] in
                      {"PyInstaller", "altgraph", "pefile", "win32ctypes"}
                      or m.startswith("webview.__pyinstaller"))
    if unwanted:
        raise ValueError(f"Build dependencies in runtime: {unwanted}")
    required = {"webview.platforms.winforms", "webview.platforms.edgechromium",
                "serial.serialwin32", "pythonnet", "clr_loader", "cffi"}
    if required - modules:
        raise ValueError(f"Missing runtime: {required - modules}")
    entries = set(archive.toc)
    names = {Path(key).name.lower() for key in entries}
    forbidden = sorted(n for n in names if n == "ucrtbase.dll"
                       or (n.startswith("api-ms-win-") and n.endswith(".dll")))
    if forbidden:
        raise ValueError(f"System CRT bundled: {forbidden}")
    missing = {"vcruntime140.dll", "vcruntime140_1.dll"} - names
    if missing:
        raise ValueError(f"Missing Visual C++ runtime: {missing}")
    required_files = {r"webview\js\api.js", r"pythonnet\runtime\Python.Runtime.dll",
                      r"webview\lib\runtimes\win-x64\native\WebView2Loader.dll",
                      r"ui\line.js", "pyi_rth_inspect", "pyi_rth_pkgutil",
                      "pyi_rth_multiprocessing", "pyi_rth_setuptools", "pyi_rth__tkinter"}
    if required_files - entries:
        raise ValueError(f"Missing files: {required_files - entries}")

    files = {"SB16remote.exe": exe.read_bytes()}
    files.update(preset_files(archive))
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        files[name] = (ROOT / name).read_bytes()
    for path in sorted((ROOT / "LICENSES").glob("*.txt")):
        files["LICENSES/" + path.name] = path.read_bytes().replace(b"\r\n", b"\n")
    # Change this inventory only after reviewing new components and license texts.
    inventory = sorted(modules) + sorted(entries) + [
        name + ":" + sha256(data).hexdigest() for name, data in files.items()
        if name.startswith("LICENSES/")]
    digest = sha256("\n".join(inventory).encode()).hexdigest()
    if digest != "4c458d7cd70b5aa1af88d7356bff17173d1580b4531e219491f3d4f29f291c19":
        raise ValueError(f"Review notices for changed inventory: {digest}")
    if not all(files.values()):
        raise ValueError("Empty file in distribution")

    target = exe.with_name("SB16remote-Windows-x64.zip")
    with zipfile.ZipFile(target, "x", zipfile.ZIP_DEFLATED) as output:
        for name, data in files.items():
            output.writestr(name, data)
    with zipfile.ZipFile(target) as check:
        if check.namelist() != list(files) or check.testzip() is not None:
            raise ValueError("Invalid archive")
        for name, data in files.items():
            if check.read(name) != data:
                raise ValueError(f"Content mismatch: {name}")
    print(len(entries), len(modules), len(files))
    for path in (exe, target):
        print(path, path.stat().st_size, sha256(path.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    package(parser.parse_args().exe)
