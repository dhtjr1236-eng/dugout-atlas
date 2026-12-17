"""Archive the exact release source from an explicit allowlist, never user data."""
from pathlib import Path
import hashlib
import json
import platform
import subprocess
import sys
import tomllib
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[2]
CODE_DIRS = ('cache', 'charts', 'config', 'controllers', 'database', 'models', 'services', 'ui', 'workers', 'tests')
ROOT_FILES = ('main.py', 'requirements.txt', 'requirements-test.txt', 'requirements-build.txt', 'constraints-release.txt',
              'pyproject.toml', '.gitignore', '.gitattributes', 'README.md', 'README.ko.md', 'README.ja.md', 'ARCHITECTURE.md', 'CHANGELOG.md',
              'install.bat', 'run.bat', 'run_debug.bat', 'verify.bat', 'diagnose_sources.py', 'diagnose_sources.bat',
              'clear_cache.bat', 'open_bref_data.bat')
RESOURCES = ('config/translations.json', 'config/player_names_seed.json', 'config/player_names_verified.json', 'config/brand_logo.png',
             'config/chevron_up.svg', 'config/chevron_down.svg',
             'config/theme.qss', 'config/dark.qss', 'database/schema.sql')


def release_files():
    """Require a clean checkout and refuse extra, missing or linked inputs."""
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=ROOT).decode('utf-8')

    revision = git('rev-parse', 'HEAD').strip()
    if git('status', '--porcelain', '--untracked-files=no'):
        raise ValueError('Commit tracked changes before making a release')
    tracked = set(git('ls-tree', '-rz', '--name-only', revision).rstrip('\0').split('\0'))
    selected = set(ROOT / name for name in (*ROOT_FILES, *RESOURCES))
    for name in CODE_DIRS:
        selected.update((ROOT / name).glob('*.py') if name == 'cache' else (ROOT / name).rglob('*.py'))
    for pattern in ('tests/fixtures/season_race/*.json', 'tests/fixtures/pitch_analysis/*.csv',
                    'docs/**/*.md', 'docs/images/*.png', 'tools/*.ps1', 'tools/*.py',
                    'tools/installer/*.py', 'tools/installer/*.md', '.github/workflows/*.yml'):
        selected.update(ROOT.glob(pattern))
    selected.update(ROOT / name for name in (
        'tools/installer/LICENSE.windows-setup-shell', 'tools/installer/installer/dugout.iss',
        'tools/installer/installer/setup.iss', 'tools/pyinstaller/DugoutAtlas.spec'))
    names = {path.relative_to(ROOT).as_posix() for path in selected}
    if names != tracked:
        raise ValueError(f'Review release allowlist differences: {sorted(names ^ tracked)}')
    if any(not path.is_file() or path.resolve() != path for path in selected):
        raise ValueError('Missing or linked release input')
    return revision, sorted(selected)


def make_archive():
    version = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']['version']
    revision, files = release_files()
    manifest = {path.relative_to(ROOT).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest() for path in files}
    info = {'version': version, 'commit': revision, 'python': sys.version, 'platform': platform.platform(),
            'source_files': len(files), 'source_sha256': manifest}
    release = ROOT / 'release'
    release.mkdir(exist_ok=True)
    (release / 'BUILD-INFO.json').write_text(json.dumps(info, indent=2), encoding='utf-8')
    with ZipFile(release / f'DugoutAtlas-v{version}-source.zip', 'w', ZIP_DEFLATED) as archive:
        for path in files:
            archive.write(path, path.relative_to(ROOT).as_posix())
        archive.writestr('SOURCE-MANIFEST.json', json.dumps(info, indent=2))
        archive.write(ROOT / 'build/licenses/BUILD-DEPENDENCIES.txt', 'BUILD-DEPENDENCIES.txt')
    with ZipFile(archive.filename) as check:
        for name, digest in manifest.items():
            if hashlib.sha256(check.read(name)).hexdigest() != digest:
                raise ValueError(f'Archive mismatch: {name}')


if __name__ == '__main__':
    make_archive()
