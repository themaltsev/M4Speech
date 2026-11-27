"""An async voice refresh must replace a saved registry token with its label."""
import ast
from pathlib import Path
from types import SimpleNamespace

source = ast.parse(Path('windows/gui.py').read_text(encoding='utf-8'))
cls = next(n for n in source.body if isinstance(n, ast.ClassDef) and n.name == 'SettingsWindow')
method = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == 'set_voices')
ns = {'ENGINE_CODES': {'🚀 Встроенная модель': 'windows'}}
exec(compile(ast.Module(body=[method], type_ignores=[]), 'voices', 'exec'), ns)
token = r'HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices\Tokens\TTS_MS_RU'
refresh = []
window = SimpleNamespace(voice_names={'windows': 'Выбранный голос (загрузка…)'},
    voice_maps={'windows': {'Выбранный голос (загрузка…)': token}},
    engine=SimpleNamespace(get=lambda: '🚀 Встроенная модель'),
    _show_voice_options=refresh.append)
ns['set_voices'](window, 'windows', {'Microsoft Irina — Russian': token})
assert window.voice_names['windows'] == 'Microsoft Irina — Russian'
assert refresh == ['windows']
assert window.voice_maps['windows'][window.voice_names['windows']] == token
ns['set_voices'](window, 'windows', {})
assert window.voice_names['windows'] == 'Сохранённый голос (недоступен)'
assert not any('HKEY_' in label for label in window.voice_maps['windows'])
assert window.voice_maps['windows'][window.voice_names['windows']] == token
print('Native voice labels: async refresh and unavailable saved token: OK')
