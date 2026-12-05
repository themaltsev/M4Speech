"""Voice selection modes must expose installed local Piper choices."""
from scripts.download_voice import FILES, files_for

assert files_for(None) == {name: checksum for name, checksum in FILES.items() if "irina" in name}
assert files_for("--all") == FILES
assert files_for("--windows") == FILES
print("Piper voice sets: default Irina; --all and --windows include all four voices: OK")
