"""Check local source metadata separately from existing public downloads."""
from __future__ import annotations

from pathlib import Path
import tomllib

from config.settings import SETTINGS


def test_current_release_version_is_consistent():
    root = Path(__file__).resolve().parents[1]
    with (root / 'pyproject.toml').open('rb') as stream:
        version = tomllib.load(stream)['project']['version']
    assert version == SETTINGS.app_version == '2.0'
    assert f'Dugout-Atlas/{version}' in SETTINGS.user_agent
    readme = (root / 'README.md').read_text(encoding='utf-8')
    assert '# ⚾ Dugout Atlas' in readme
    assert '[한국어](README.ko.md)' in readme
    assert (root / 'README.ko.md').is_file()
    # Never route users to an unpublished Setup while developing the next version.
    for name in ('README.md', 'README.ko.md', 'docs/USER_GUIDE.md', 'docs/WINDOWS_PACKAGING_GUIDE_KO.md'):
        doc = (root / name).read_text(encoding='utf-8')
        if name.startswith("README"):
            assert f'# ⚾ Dugout Atlas v{version}' in doc
            assert f'docs/PATCH_v{version}.md' in doc
        assert f'DugoutAtlas-v{version}-Setup.exe' in doc
        assert 'https://github.com/dhtjr1236-eng/dugout-atlas/releases)' in doc
        assert '/releases/download/v' not in doc and '/releases/tag/v' not in doc
        assert 'v1.95' not in doc
    assert (root / 'CHANGELOG.md').read_text(encoding='utf-8').startswith(f"## {version} ")
    assert (root / f'docs/PATCH_v{version}.md').is_file()
    workflow = (root / '.github/workflows/windows-release.yml').read_text(encoding='utf-8')
    assert f"tags: ['v{version}']" in workflow
    assert f'--notes-file docs/PATCH_v{version}.md' in workflow
    for suffix in ('Setup.exe', 'source.zip', 'SHA256SUMS.txt'):
        assert f'release/DugoutAtlas-v{version}-{suffix}' in workflow
