"""Keep the install path independent of an unpublished tag."""
from pathlib import Path
import re
import tomllib

from config.settings import SETTINGS

ROOT = Path(__file__).resolve().parents[1]
LATEST = "https://github.com/dhtjr1236-eng/dugout-atlas/releases/latest"


def test_current_release_version_is_consistent():
    version = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']['version']
    assert version == SETTINGS.app_version
    assert f'Dugout-Atlas/{version}' in SETTINGS.user_agent
    assert (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8').startswith(f"## {version} ")
    notes = f'docs/PATCH_v{version}.md'
    assert (ROOT / notes).read_text(encoding='utf-8').startswith(f'# Dugout Atlas {version}')
    workflow = (ROOT / '.github/workflows/windows-release.yml').read_text(encoding='utf-8')
    assert f"tags: ['v{version}']" in workflow
    assert f'--notes-file {notes}' in workflow
    assert '--verify-tag --draft' in workflow
    for suffix in ('Setup.exe', 'source.zip', 'SHA256SUMS.txt'):
        assert f'release/DugoutAtlas-v{version}-{suffix}' in workflow
    for name in ('README.md', 'README.ko.md', 'README.ja.md'):
        doc = (ROOT / name).read_text(encoding='utf-8')
        assert doc.startswith('# Dugout Atlas')
        assert f'v{version}' in doc and notes in doc
        assert 'docs/images/player.png' in doc
        assert LATEST in doc and '/releases/download/' not in doc
    for name in ('USER_GUIDE.md', 'GUIDE.ja.md', 'WINDOWS_PACKAGING_GUIDE_KO.md'):
        guide = (ROOT / 'docs' / name).read_text(encoding='utf-8')
        assert f'DugoutAtlas-v{version}-Setup.exe' in guide
        assert LATEST in guide and '/releases/download/' not in guide


def test_repository_document_links():
    for page in [*ROOT.glob('*.md'), *(ROOT / 'docs').rglob('*.md')]:
        for target in re.findall(r'\]\(([^)\s]+)\)', page.read_text(encoding='utf-8')):
            if target.startswith(('https://', 'http://', '#')):
                continue
            path = (page.parent / target.split('#')[0]).resolve()
            assert path.is_relative_to(ROOT) and path.exists(), (page.name, target)
