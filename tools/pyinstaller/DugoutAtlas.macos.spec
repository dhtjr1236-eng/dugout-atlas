# macOS arm64/x86_64 .app bundle build.
# Supports DUGOUT_ATLAS_IDENTITY=prod (default) or dev/clone for isolated side-by-side testing.
import os
from pathlib import Path
import tomllib
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

root = Path(SPECPATH).resolve().parents[1]
identity = 'dev' if os.environ.get('DUGOUT_ATLAS_IDENTITY', '').strip().lower() in {'dev', 'clone'} else 'prod'
app_display_name = 'Dugout Atlas Dev' if identity == 'dev' else 'Dugout Atlas'
bundle_id = 'com.dhtjr1236.dugoutatlas.dev' if identity == 'dev' else 'com.dhtjr1236.dugoutatlas'
bundle_name = 'DugoutAtlasDev.app' if identity == 'dev' else 'DugoutAtlas.app'

datas = [(str(root / name), str(Path(name).parent)) for name in (
    'config/translations.json', 'config/theme.qss', 'config/dark.qss',
    'config/chevron_up.svg', 'config/chevron_down.svg',
    'config/brand_logo.png', 'config/player_names_seed.json', 'config/player_names_verified.json',
    'config/doctor/codes.json', 'config/doctor/knowledge.json',
    'config/doctor/authority.json', 'config/doctor/manifest.json',
    'database/schema.sql',
    'LICENSE', 'NOTICE', 'docs/MACOS_PACKAGING_GUIDE_KO.md', 'docs/MACOS_STATUS.md',
)]
licenses_dir = root / 'build' / 'licenses'
if licenses_dir.is_dir():
    datas += [(str(licenses_dir), 'licenses')]

datas += collect_data_files('pybaseball', excludes=['**/tests/**'])
hiddenimports = collect_submodules('pybaseball', filter=lambda name: '.tests' not in name)
hiddenimports += ['PyQt6.QtSvg', 'PyQt6.QtSvgWidgets', 'matplotlib.backends.backend_qtagg']
hiddenimports += ['lxml', 'lxml.etree', 'lxml._elementpath', 'bs4.builder._lxml']

version = tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))['project']['version']
icns_path = root / 'tools/installer/assets/app.icns'

a = Analysis(
    [str(root / 'main.py')],
    pathex=[str(root)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=['PySide2', 'PySide6', 'PyQt5', 'pytest', 'IPython', 'tkinter'],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='DugoutAtlas',
    debug=False,
    strip=False,
    upx=False,
    console=False,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='DugoutAtlas')
app = BUNDLE(
    coll,
    name=bundle_name,
    icon=str(icns_path) if icns_path.is_file() else None,
    bundle_identifier=bundle_id,
    info_plist={
        'CFBundleName': app_display_name,
        'CFBundleDisplayName': app_display_name,
        'CFBundleShortVersionString': version,
        'CFBundleVersion': version,
        'LSMinimumSystemVersion': '14.0',
        'NSHighResolutionCapable': True,
        'NSRequiresAquaSystemAppearance': False,
        'DugoutAtlasIdentity': identity,
    },
)
