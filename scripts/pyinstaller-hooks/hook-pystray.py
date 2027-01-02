"""Collect pystray package assets without recursive imports in Wine subprocesses."""
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

datas = collect_data_files("pystray", include_py_files=False)
binaries = collect_dynamic_libs("pystray")
