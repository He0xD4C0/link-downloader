"""Build a source-based macOS preview ZIP from the checked-out port branch."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import zipfile


ROOT = Path(__file__).resolve().parent.parent
NAME = 'LinkDownloader-Mac-2.9.2-preview1'
ROOT_FILES = ('LICENSE', 'README.md', 'README-MAC.md', 'requirements-macos.txt',
              '1-安装.command', '2-诊断.command', 'notices/common.txt', 'notices/manifest.json',
              'tests/test_macos_preview.py')


def project_files():
    files = {ROOT / n for n in ROOT_FILES}
    for p in (ROOT / 'app').rglob('*.py'):
        if '__pycache__' not in p.parts:
            files.add(p)
    for p in (ROOT / 'macos').glob('*'):
        if p.suffix in ('.py', '.command') and p.is_file():
            files.add(p)
    for p in sorted(files):
        if not p.is_file() or p.is_symlink():
            raise ValueError(f'Missing or unexpected linked source: {p}')
        yield p


def build(output: Path):
    output.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation avoids overwriting an existing archive.
    with zipfile.ZipFile(output, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        manifest = []
        for p in project_files():
            relative = p.relative_to(ROOT).as_posix()
            data = p.read_bytes()
            info = zipfile.ZipInfo(f'{NAME}/{relative}')
            info.create_system = 3
            info.external_attr = ((0o100755 if p.suffix == '.command' else 0o100644) << 16)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
            manifest.append(f'{hashlib.sha256(data).hexdigest()}  {relative}\n')
        archive.writestr(f'{NAME}/SHA256SUMS.txt', ''.join(manifest))
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'dist' / f'{NAME}.zip')
    args = parser.parse_args()
    print(build(args.output))
