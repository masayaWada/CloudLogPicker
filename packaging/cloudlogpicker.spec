# PyInstaller spec (one-folder build). Design choice: one-folder, not one-file, so that the
# LGPL Qt libraries remain replaceable DLLs next to the executable (docs/05 §6; validation
# task V-PKG-LGPL). Build on Windows 11 x64: `uv run pyinstaller packaging/cloudlogpicker.spec`.
# ruff: noqa
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

hiddenimports = (
    collect_submodules("azure.mgmt.network")
    + collect_submodules("azure.mgmt.monitor")
    + collect_submodules("azure.mgmt.storage")
    + collect_submodules("azure.mgmt.cdn")
    + collect_submodules("azure.mgmt.frontdoor")
    + collect_submodules("azure.mgmt.resource")
    + ["awscrt", "ijson.backends.yajl2_c", "ijson.backends.python"]
)
datas = collect_data_files("cloudlogpicker", includes=["resources/**/*"]) + collect_data_files("botocore")

a = Analysis(
    ["../src/cloudlogpicker/__main__.py"],
    pathex=["../src"],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "PySide6.QtWebEngineCore", "PySide6.Qt3DCore", "PySide6.QtQuick"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="CloudLogPicker",
    console=False,
    icon=None,  # TODO: ICO not yet created (assets/README.md); do not alter the approved logo
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="CloudLogPicker", upx=False)
