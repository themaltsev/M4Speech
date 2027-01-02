"""Collect Piper runtime assets without importing its native extensions under Wine.

--collect-all piper calls collect_submodules in an isolated Python subprocess,
which may crash with Wine 9 ucrtbase.dll.crealf. This hook collects files
without recursively importing all Piper submodules.
"""
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

datas = collect_data_files("piper", include_py_files=False)
binaries = collect_dynamic_libs("piper")
