"""Unpack XAPK / APKS / APKM containers for workbench installation.

A bundle is a plain zip that carries one base APK, optional ABI / density split
APKs and an ``Android/obb/<package>/`` payload. ``adb install`` cannot consume
the archive, so the workbench extracts it, installs every APK with
``install-multiple`` and pushes the OBB tree separately.

The module only reads and writes local files; every archive member is checked
before extraction so a crafted container cannot escape the temporary folder.
"""
from __future__ import annotations

import json
import shutil
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from .errors import ConfigError

BUNDLE_SUFFIXES = ('.xapk', '.apks', '.apkm')
APK_SUFFIX = '.apk'
OBB_ROOT = 'Android/obb'
MAX_UNPACKED_BYTES = 8 * 1024**3
MAX_MEMBERS = 400


@dataclass
class Bundle:
    """Extracted container: APKs in install order, OBB folders and identity."""

    apks: list[Path] = field(default_factory=list)
    obb: list[Path] = field(default_factory=list)
    package: str = ''
    label: str = ''

    @property
    def splits(self) -> int:
        return max(0, len(self.apks) - 1)

    def public(self) -> dict:
        return {'apks': [path.name for path in self.apks], 'splits': self.splits,
                'obb': [path.name for path in self.obb], 'package': self.package, 'label': self.label}


def is_bundle_name(filename: str) -> bool:
    return filename.lower().endswith(BUNDLE_SUFFIXES)


def _safe_member(name: str) -> PurePosixPath:
    path = PurePosixPath(name.replace('\\', '/'))
    if path.is_absolute() or '..' in path.parts or not path.parts:
        raise ConfigError(f'安装包内含不安全的路径：{name}')
    return path


def _manifest(archive: zipfile.ZipFile) -> dict:
    names = {name for name in archive.namelist()}
    for candidate in ('manifest.json', 'meta/manifest.json', 'info.json'):
        if candidate not in names:
            continue
        try:
            raw = archive.read(candidate)
        except (KeyError, OSError, zipfile.BadZipFile):
            continue
        if len(raw) > 4 * 1024**2:
            continue
        try:
            data = json.loads(raw.decode('utf-8', 'replace'))
        except (ValueError, UnicodeDecodeError):
            continue
        if isinstance(data, dict):
            return data
    return {}


def _split_names(manifest: dict) -> set[str]:
    entries = manifest.get('split_apks') or manifest.get('splits') or []
    names = set()
    if isinstance(entries, list):
        for item in entries:
            if isinstance(item, dict):
                value = item.get('file') or item.get('path') or ''
            else:
                value = item if isinstance(item, str) else ''
            if isinstance(value, str) and value.strip():
                names.add(value.strip().replace('\\', '/'))
    return names


def _split_like(name: str, splits: set[str]) -> bool:
    if name in splits:
        return True
    base = name.rsplit('/', 1)[-1].lower()
    if base.startswith('config.'):
        return True
    if base.startswith(('split_config.', 'split_', 'feature-', 'feature_')):
        return True
    return 'config.' in base


def _order(apk_names: list[str], sizes: dict[str, int], splits: set[str]) -> list[str]:
    """Base APK first; the base is the largest member that is not a split."""
    ordered = sorted(apk_names)
    base = [name for name in ordered if not _split_like(name, splits)]
    if not base:
        base = [max(ordered, key=lambda name: sizes.get(name, 0))]
    primary = max(base, key=lambda name: sizes.get(name, 0))
    return [primary] + [name for name in ordered if name != primary]


def _package_from(names: list[str], manifest: dict, obb_packages: list[str]) -> str:
    declared = manifest.get('package_name') or manifest.get('package')
    if isinstance(declared, str) and declared.strip():
        return declared.strip()
    if obb_packages:
        return obb_packages[0]
    for name in names:
        stem = name.rsplit('/', 1)[-1][:-len(APK_SUFFIX)]
        if stem.count('.') >= 2 and not stem.lower().startswith(('config', 'split', 'base', 'feature')):
            return stem
    return ''


def scan(path) -> dict:
    """Read a container's table of contents without extracting anything."""
    try:
        archive = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
        raise ConfigError('安装包不是有效的 zip 压缩文件')
    with archive:
        infos = [item for item in archive.infolist() if not item.filename.startswith('__MACOSX/')]
        apks = [item for item in infos if item.filename.lower().endswith(APK_SUFFIX)]
        obb = [item for item in infos if item.filename.replace('\\', '/').startswith(OBB_ROOT + '/')]
        if not apks:
            raise ConfigError('压缩包里没有找到 APK 文件')
        if len(infos) > MAX_MEMBERS:
            raise ConfigError('压缩包文件数量过多，已拒绝解包')
        unpacked = sum(item.file_size for item in apks + obb)
        if unpacked > MAX_UNPACKED_BYTES:
            raise ConfigError('安装包解压后超过 8 GiB，已拒绝解包')
        manifest = _manifest(archive)
        splits = _split_names(manifest)
        sizes = {item.filename: item.file_size for item in apks}
        ordered = _order([item.filename for item in apks], sizes, splits)
        obb_names = [item.filename.replace('\\', '/') for item in obb]
        packages = sorted({name.split('/')[2] for name in obb_names if len(name.split('/')) > 3})
        package = _package_from(ordered, manifest, packages)
        label = manifest.get('name') or manifest.get('label') or ''
        return {'apks': ordered, 'splits': splits, 'obb': obb_names, 'obb_packages': packages,
                'package': package, 'label': label if isinstance(label, str) else '',
                'bytes': unpacked}


def extract(path, destination) -> Bundle:
    """Extract the APKs and OBB tree of *path* into *destination*."""
    contents = scan(path)
    destination = Path(destination)
    wanted = list(contents['apks']) + list(contents['obb'])
    written = 0
    with zipfile.ZipFile(path) as archive:
        for name in wanted:
            target = destination.joinpath(*_safe_member(name).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                with archive.open(name) as source, target.open('wb') as output:
                    shutil.copyfileobj(source, output, 1024 * 256)
            except (KeyError, OSError, zipfile.BadZipFile) as exc:
                raise ConfigError(f'解包 {name} 失败：{exc}')
            written += target.stat().st_size
            if written > MAX_UNPACKED_BYTES:
                raise ConfigError('安装包解压后超过 8 GiB，已停止解包')
    packages = contents['obb_packages']
    return Bundle(apks=[destination.joinpath(*_safe_member(name).parts) for name in contents['apks']],
                  obb=[destination / OBB_ROOT / name for name in packages],
                  package=contents['package'], label=contents['label'])


def describe(path) -> str:
    contents = scan(path)
    parts = [f'{len(contents["apks"])} 个 APK']
    if contents['obb']:
        parts.append(f'{len(contents["obb"])} 个资源文件')
    if contents['package']:
        parts.append(contents['package'])
    return ' · '.join(parts)
