"""Build the source release without runtime state, device backups or dependencies."""
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / 'butterfly_station_v2.zip'


def main():
    files = set()
    for pattern in ('*.py', '*.md', '*.bat', '*.ps1', 'requirements.txt', '.gitignore'):
        files.update(ROOT.glob(pattern))
    for folder in ('examples', 'gateway_bridge', 'ui_v2'):
        files.update(p for p in (ROOT / folder).rglob('*') if p.is_file() and '__pycache__' not in p.parts)
    files.update((ROOT / 'build_gateway').glob('gateway_bridge.ino*.bin'))
    files.add(ROOT / 'artifacts/verification.json')
    files.add(ROOT / 'artifacts/v2/verification.json')
    with zipfile.ZipFile(OUTPUT, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(files):
            archive.write(path, 'butterfly_station/' + path.relative_to(ROOT).as_posix())
    with zipfile.ZipFile(OUTPUT) as archive:
        assert archive.testzip() is None
        assert not any(part in name.split('/') for name in archive.namelist()
                       for part in ('.vendor', 'deployments', '__pycache__', '.pip-tmp'))
        assert not any(name.endswith('mission.local.json') for name in archive.namelist())
        print(f'{OUTPUT}: {len(archive.namelist())} files, {OUTPUT.stat().st_size} bytes')


if __name__ == '__main__':
    main()
