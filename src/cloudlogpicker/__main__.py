from __future__ import annotations

import json
import sys


def self_test() -> dict[str, str]:
    """Headless packaging smoke test (T30): import bundled native deps without network or GUI."""
    import importlib

    results: dict[str, str] = {}
    for mod in (
        "PySide6.QtWidgets",
        "PySide6.QtNetwork",
        "boto3",
        "awscrt",
        "azure.identity",
        "azure.storage.blob",
        "azure.mgmt.network",
        "azure.mgmt.monitor",
        "pyarrow.parquet",
        "ijson",
        "cloudlogpicker.ui.main_window",
    ):
        try:
            importlib.import_module(mod)
            results[mod] = "ok"
        except Exception as exc:
            results[mod] = f"error: {type(exc).__name__}"
    try:
        from cloudlogpicker.ui import i18n

        translated = i18n.Translator("ja").tr("nav.retrieve") != "nav.retrieve"
        results["i18n"] = "ok" if translated else "error"
    except Exception as exc:
        results["i18n"] = f"error: {type(exc).__name__}"
    return results


def run_self_test() -> int:
    """Never raise: the frozen windowed EXE would block on a modal error dialog."""
    try:
        res = self_test()
    except Exception as exc:
        res = {"self_test": f"error: {type(exc).__name__}"}
    print(json.dumps(res, indent=2))
    return 0 if all(v == "ok" for v in res.values()) else 1


def main() -> int:
    from cloudlogpicker import __version__

    if "--version" in sys.argv:
        print(__version__)
        return 0
    if "--self-test" in sys.argv:
        return run_self_test()
    from cloudlogpicker.ui.app import run

    return run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
