"""Bundle ONNX Runtime native libraries without importing its native extension under Wine.

PyInstaller's --collect-all onnxruntime recursively imports submodules in an
isolated subprocess, which can crash on Wine. Let PyInstaller discover Python
imports normally; explicitly collect runtime DLLs and package data.
"""
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

datas = collect_data_files("onnxruntime", include_py_files=False)
binaries = collect_dynamic_libs("onnxruntime")
