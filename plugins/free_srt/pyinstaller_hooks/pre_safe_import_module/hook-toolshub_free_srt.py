from pathlib import Path


def pre_safe_import_module(api):
    # Make the package's freesrt compatibility path visible to PyInstaller.
    api.append_package_path(str(Path(__file__).resolve().parents[2] / "freesrt"))
