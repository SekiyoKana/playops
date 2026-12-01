"""Managed Android Emulator plugin with online and offline SDK installation."""
from __future__ import annotations

import hashlib
import json
import os
import re
import platform
import shutil
import stat
import struct
import tempfile
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
import uuid
from pathlib import Path, PurePosixPath
from urllib.parse import urljoin, urlparse

from filelock import FileLock

from .adb_runtime import ADBRuntime, cache_directory
from .errors import DeviceError

REPOSITORY = 'https://dl.google.com/android/repository/'
AVD_NAME = 'PlayOps_Builtin_35'
MAX_EMULATOR_BYTES = 2 * 1024**3
MAX_IMAGE_BYTES = 4 * 1024**3
MAX_EXTRACTED_BYTES = 12 * 1024**3


def host():
    system, machine = platform.system(), platform.machine().lower()
    arm = machine in {'arm64', 'aarch64'}
    if system == 'Darwin' and (arm or machine in {'x86_64', 'amd64'}):
        return 'macosx', 'aarch64' if arm else 'x64', 'arm64-v8a' if arm else 'x86_64'
    if system in {'Windows', 'Linux'} and machine in {'x86_64', 'amd64'}:
        return system.lower(), 'x64', 'x86_64'
    raise DeviceError(f'Android 插件暂不支持 {system} / {machine}')


def official_url(url):
    parsed = urlparse(url)
    if parsed.scheme != 'https' or parsed.netloc != 'dl.google.com' or not parsed.path.startswith('/android/repository/'):
        raise DeviceError('Android 插件下载地址不属于 Google 官方仓库')
    return url


def fetch_xml(url):
    with urllib.request.urlopen(official_url(url), timeout=45) as response:
        official_url(response.url)
        data = response.read(12 * 1024 * 1024 + 1)
    if len(data) > 12 * 1024 * 1024:
        raise DeviceError('Android 仓库清单超出大小限制')
    return ET.fromstring(data)


def package(root, name, base, os_name, arch):
    candidates = [p for p in root.findall('remotePackage') if p.get('path') == name
                  and (p.find('channelRef') is None or p.find('channelRef').get('ref') == 'channel-0')]
    candidates.sort(key=lambda p: tuple(int(p.findtext(f'revision/{k}', '0')) for k in ('major', 'minor', 'micro')), reverse=True)
    for p in candidates:
        for a in p.findall('archives/archive'):
            if a.findtext('host-os', os_name) != os_name or a.findtext('host-arch', arch) != arch:
                continue
            complete = a.find('complete')
            checksum = complete.find('checksum')
            algorithm = checksum.get('type', 'sha1')
            if algorithm not in {'sha1', 'sha256'}:
                raise DeviceError('仓库清单包含不支持的校验算法')
            ref = p.find('uses-license').get('ref')
            license_text = next((x.text for x in root.findall('license') if x.get('id') == ref), None)
            if not license_text:
                raise DeviceError('仓库清单缺少许可条款')
            return dict(id=name, version='.'.join(p.findtext(f'revision/{k}', '0') for k in ('major', 'minor', 'micro')),
                        url=official_url(urljoin(base, complete.findtext('url'))), size=int(complete.findtext('size')),
                        algorithm=algorithm, checksum=checksum.text.strip(), license_id=ref, license=license_text)
    raise DeviceError(f'未找到适合当前系统的稳定版组件：{name}')


class AndroidPlugin:
    def __init__(self, directory=None):
        self.directory = Path(directory) if directory else cache_directory().parent / 'android-plugin'
        self.lock = threading.RLock()
        self.thread = None
        self.catalogue = None
        self.state = 'ready' if self.valid() else 'not_installed'
        self.phase, self.error = '', None
        self.downloaded = self.total = 0

    @property
    def sdk(self):
        return self.directory / 'sdk'

    @property
    def avd_home(self):
        return self.directory / 'avd'

    @property
    def executable(self):
        return self.sdk / 'emulator' / ('emulator.exe' if os.name == 'nt' else 'emulator')

    def valid(self):
        try:
            info = json.loads((self.directory / 'installed.json').read_text())
            image = self.sdk / info['image_path']
            return (self.executable.is_file() and (image / 'system.img').is_file()
                    and (image / 'ramdisk.img').is_file() and (self.avd_home / f'{AVD_NAME}.ini').is_file())
        except (OSError, ValueError, KeyError):
            return False

    def status(self):
        try:
            os_name, arch, abi = host()
            offline = dict(supported=True, host=os_name, architecture=arch, abi=abi, api_level=35)
        except DeviceError as exc:
            offline = dict(supported=False, error=str(exc))
        with self.lock:
            return dict(status=self.state, phase=self.phase, error=self.error,
                        downloaded_bytes=self.downloaded, total_bytes=self.total,
                        progress=round(self.downloaded / self.total * 100, 1) if self.total else 0,
                        avd=AVD_NAME, installed=self.valid(), source='Google Android SDK',
                        path=str(self.directory), offline=offline)

    @staticmethod
    def _check_emulator(stream, os_name, arch):
        """Check the uploaded executable's host format without running it."""
        header = stream.read(64)
        expected_cpu = 0x100000C if arch == 'aarch64' else 0x1000007
        valid = False
        if os_name == 'linux':
            valid = (len(header) >= 20 and header[:6] == b'\x7fELF\x02\x01'
                     and int.from_bytes(header[18:20], 'little') == 62)
        elif os_name == 'windows' and len(header) == 64 and header[:2] == b'MZ':
            offset = int.from_bytes(header[60:64], 'little')
            if 64 <= offset <= 1024 * 1024:
                stream.seek(offset)
                valid = stream.read(6) == b'PE\0\0\x64\x86'
        elif os_name == 'macosx' and len(header) >= 8:
            magic = header[:4]
            if magic in {b'\xcf\xfa\xed\xfe', b'\xfe\xed\xfa\xcf'}:
                endian = 'little' if magic == b'\xcf\xfa\xed\xfe' else 'big'
                valid = int.from_bytes(header[4:8], endian) == expected_cpu
            elif magic in {b'\xca\xfe\xba\xbe', b'\xca\xfe\xba\xbf'}:
                count = int.from_bytes(header[4:8], 'big')
                if 0 < count <= 16:
                    stream.seek(8)
                    size = 32 if magic[-1] == 0xBF else 20
                    entries = stream.read(count * size)
                    valid = (len(entries) == count * size and any(
                        struct.unpack_from('>I', entries, i * size)[0] == expected_cpu for i in range(count)))
        if not valid:
            raise DeviceError('模拟器组件与运行 PlayOps 的操作系统或 CPU 架构不匹配')

    def import_archives(self, emulator_archive, image_archive, accepted):
        """Install user-supplied Google SDK ZIPs without fetching the catalogue."""
        if not accepted:
            raise DeviceError('请阅读并接受所上传 Android SDK 组件随附的许可条款')
        os_name, arch, abi = host()
        with self.lock:
            if self.state == 'installing':
                raise DeviceError('Android 插件正在安装，请等待当前安装结束')
            if self.valid():
                raise DeviceError('Android 插件已安装，可直接启动内置模拟器')
            self.state, self.error, self.phase = 'installing', None, '检查离线安装包'
            self.downloaded = self.total = 0
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            with FileLock(str(self.directory / 'install.lock'), timeout=1):
                if self.valid():
                    self.state, self.phase = 'ready', '安装完成'
                    return self.status()
                with zipfile.ZipFile(emulator_archive) as emulator, zipfile.ZipFile(image_archive) as image:
                    if sum(i.file_size for z in (emulator, image) for i in z.infolist()) > MAX_EXTRACTED_BYTES:
                        raise DeviceError('Android 组件解压总大小超出 12 GiB 限制')
                    with emulator.open('emulator/' + self.executable.name) as stream:
                        self._check_emulator(stream, os_name, arch)
                    metadata = image.getinfo(f'{abi}/source.properties')
                    if metadata.file_size > 64 * 1024:
                        raise DeviceError('Android 系统镜像元数据超出大小限制')
                    properties = dict(line.split('=', 1) for line in image.read(metadata).decode('utf-8-sig').splitlines()
                                      if '=' in line and not line.lstrip().startswith('#'))
                    properties = {k.strip(): v.strip() for k, v in properties.items()}
                    if (properties.get('AndroidVersion.ApiLevel') != '35'
                            or properties.get('SystemImage.Abi') != abi
                            or properties.get('SystemImage.TagId') != 'default'):
                        raise DeviceError(f'请选择 Android 15（API 35）default / {abi} 系统镜像')
                    for name in ('system.img', 'ramdisk.img'):
                        if image.getinfo(f'{abi}/{name}').file_size == 0:
                            raise DeviceError('Android 系统镜像文件不完整')
                if shutil.disk_usage(self.directory).free < MAX_EXTRACTED_BYTES:
                    raise DeviceError('Android 插件安装及首次启动需要至少 12 GiB 可用磁盘空间')
                with tempfile.TemporaryDirectory(prefix='.install-', dir=self.directory) as folder:
                    stage = Path(folder)
                    sdk = stage / 'sdk'
                    self.phase = '解压离线模拟器组件'
                    self.extract(emulator_archive, sdk)
                    self.phase = '解压离线系统镜像'
                    self.extract(image_archive, stage / 'image')
                    image_path = f'system-images/android-35/default/{abi}'
                    destination = sdk / image_path
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    (stage / 'image' / abi).rename(destination)
                    if os.name != 'nt':
                        (sdk / 'emulator' / self.executable.name).chmod(0o755)
                    # Prepare the bundled ADB before publishing the imported SDK.
                    self._copy_platform_tools(sdk)
                    self.phase = '创建虚拟设备'
                    if self.sdk.exists():
                        shutil.rmtree(self.sdk)
                    sdk.rename(self.sdk)
                    self._create_avd(abi, image_path)
                    marker = self.directory / 'installed.tmp'
                    marker.write_text(json.dumps(dict(image_path=image_path, abi=abi, source='offline',
                                                      packages=[], accepted_at=time.time())))
                    marker.replace(self.directory / 'installed.json')
                with self.lock:
                    self.state, self.phase = 'ready', '离线安装完成'
                return self.status()
        except Exception as exc:
            if isinstance(exc, DeviceError):
                message = str(exc)
            elif isinstance(exc, KeyError):
                message = f'安装包缺少必要组件，请选择匹配当前主机的模拟器和 Android 15 default / {abi} 原始 ZIP 文件'
            elif isinstance(exc, OSError):
                message = f'离线安装文件操作失败：{exc}'
            else:
                message = '离线安装失败，请检查 ZIP 文件及组件内容是否完整'
            with self.lock:
                self.state, self.error = 'error', message[:600]
            raise DeviceError(self.error) from exc

    def catalog(self):
        with self.lock:
            if self.catalogue:
                return self.catalogue
        os_name, arch, abi = host()
        core = fetch_xml(REPOSITORY + 'repository2-3.xml')
        image_base = REPOSITORY + 'sys-img/android/'
        images = fetch_xml(image_base + 'sys-img2-3.xml')
        packages = [package(core, 'emulator', REPOSITORY, os_name, arch),
                    package(images, f'system-images;android-35;default;{abi}', image_base, os_name, arch)]
        result = dict(packages=packages, abi=abi, download_bytes=sum(p['size'] for p in packages),
                      required_free_bytes=12 * 1024**3,
                      license_digest=hashlib.sha256(json.dumps(packages, sort_keys=True).encode()).hexdigest())
        with self.lock:
            self.catalogue = result
        return result

    def start(self, accepted, digest):
        catalogue = self.catalog()
        if not accepted or digest != catalogue['license_digest']:
            raise DeviceError('请阅读并接受当前版本的 Android SDK 许可条款')
        with self.lock:
            if self.state == 'installing' or self.valid():
                return self.status()
            self.state, self.error, self.phase = 'installing', None, '准备安装'
            self.downloaded, self.total = 0, catalogue['download_bytes']
            self.thread = threading.Thread(target=self._install, args=(catalogue,), daemon=True, name='android-plugin')
            self.thread.start()
            return self.status()

    def _download(self, item, destination):
        checksum = hashlib.new(item['algorithm'])
        count = 0
        with urllib.request.urlopen(official_url(item['url']), timeout=60) as response, destination.open('wb') as out:
            official_url(response.url)
            while chunk := response.read(1024 * 1024):
                count += len(chunk)
                if count > item['size']:
                    raise DeviceError('下载文件超过仓库声明的大小')
                out.write(chunk)
                checksum.update(chunk)
                with self.lock:
                    self.downloaded += len(chunk)
        if count != item['size'] or checksum.hexdigest() != item['checksum']:
            raise DeviceError('Android 组件下载校验失败，请重试')

    @staticmethod
    def extract(archive, target):
        with zipfile.ZipFile(archive) as z:
            if sum(i.file_size for i in z.infolist()) > 12 * 1024**3:
                raise DeviceError('Android 组件解压大小超出限制')
            for i in z.infolist():
                path = PurePosixPath(i.filename)
                if path.is_absolute() or '..' in path.parts or '\\' in i.filename or ':' in i.filename or stat.S_ISLNK(i.external_attr >> 16):
                    raise DeviceError('Android 组件压缩包包含无效路径')
                dest = target.joinpath(*path.parts)
                if i.is_dir():
                    dest.mkdir(parents=True, exist_ok=True)
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                with z.open(i) as src, dest.open('wb') as out:
                    shutil.copyfileobj(src, out)
                if os.name != 'nt':
                    dest.chmod(0o755 if (i.external_attr >> 16) & 0o111 else 0o644)

    def _install(self, catalogue):
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            with FileLock(str(self.directory / 'install.lock'), timeout=1):
                if self.valid():
                    self.state = 'ready'
                    return
                if shutil.disk_usage(self.directory).free < catalogue['required_free_bytes']:
                    raise DeviceError('Android 插件安装及首次启动需要至少 12 GiB 可用磁盘空间')
                with tempfile.TemporaryDirectory(prefix='.install-', dir=self.directory) as folder:
                    stage = Path(folder)
                    sdk = stage / 'sdk'
                    for index, item in enumerate(catalogue['packages']):
                        self.phase = f'下载 {item["id"]}'
                        archive = stage / f'{index}.zip'
                        self._download(item, archive)
                        self.phase = f'解压 {item["id"]}'
                        if index == 0:
                            self.extract(archive, sdk)
                        else:
                            image_stage = stage / 'image'
                            self.extract(archive, image_stage)
                            source = image_stage / catalogue['abi']
                            image = sdk / 'system-images/android-35/default' / catalogue['abi']
                            image.parent.mkdir(parents=True, exist_ok=True)
                            source.rename(image)
                        archive.unlink()
                    executable = sdk / 'emulator' / self.executable.name
                    image_path = f'system-images/android-35/default/{catalogue["abi"]}'
                    if not executable.is_file() or not (sdk / image_path / 'system.img').is_file() or not (sdk / image_path / 'ramdisk.img').is_file():
                        raise DeviceError('Android 插件安装文件不完整')
                    self.phase = '创建虚拟设备'
                    if self.sdk.exists():
                        shutil.rmtree(self.sdk)
                    sdk.rename(self.sdk)
                    self.ensure_platform_tools()
                    self._create_avd(catalogue['abi'], image_path)
                    licenses = self.sdk / 'licenses'
                    licenses.mkdir(exist_ok=True)
                    for item in catalogue['packages']:
                        (licenses / item['license_id']).write_text(hashlib.sha1(item['license'].encode()).hexdigest() + '\n')
                    info = dict(image_path=image_path, abi=catalogue['abi'], packages=catalogue['packages'],
                                accepted_at=time.time(), license_digest=catalogue['license_digest'])
                    marker = self.directory / 'installed.tmp'
                    marker.write_text(json.dumps(info))
                    marker.replace(self.directory / 'installed.json')
                self.state, self.phase = 'ready', '安装完成'
        except Exception as exc:
            with self.lock:
                self.state = 'error'
                self.error = str(exc)[:600]

    def ensure_platform_tools(self):
        self._copy_platform_tools(self.sdk)

    @staticmethod
    def _copy_platform_tools(sdk):
        destination = sdk / 'platform-tools'
        executable = destination / ('adb.exe' if os.name == 'nt' else 'adb')
        if not executable.is_file():
            source = Path(ADBRuntime().ensure()).parent
            shutil.copytree(source, destination, dirs_exist_ok=True)

    def owns_avd(self, name):
        return bool(re.fullmatch(r'PlayOps_Builtin_35(?:_[0-9a-f]{12})?', name or ''))

    def create_instance(self, name):
        if not self.valid():
            raise DeviceError('请先安装 Android 模拟器插件')
        with self.lock, FileLock(str(self.directory / 'instances.lock')):
            if not self.valid():
                raise DeviceError('请先安装 Android 模拟器插件')
            info = json.loads((self.directory / 'installed.json').read_text())
            avd_name = AVD_NAME + '_' + uuid.uuid4().hex[:12]
            properties = (self.avd_home / f'{AVD_NAME}.avd' / 'config.ini').read_text()
            options = dict(tuple(part.strip() for part in line.split('=', 1)) for line in properties.splitlines() if '=' in line)
            try:
                self._create_avd(options['abi.type'], info['image_path'], avd_name, name)
            except Exception:
                shutil.rmtree(self.avd_home / f'{avd_name}.avd', ignore_errors=True)
                (self.avd_home / f'{avd_name}.ini').unlink(missing_ok=True)
                raise
            return avd_name

    def _create_avd(self, abi, image_path, avd_name=AVD_NAME, display_name='PlayOps Android 15'):
        self.avd_home.mkdir(parents=True, exist_ok=True)
        avd = self.avd_home / f'{avd_name}.avd'
        avd.mkdir(exist_ok=True)
        (self.avd_home / f'{avd_name}.ini').write_text(f'avd.ini.encoding=UTF-8\npath={avd}\ntarget=android-35\n')
        options = {'AvdId': avd_name, 'avd.ini.displayname': display_name.replace('\n', ' ').replace('\r', ' '), 'abi.type': abi,
                   'hw.cpu.arch': 'arm64' if abi == 'arm64-v8a' else 'x86_64', 'hw.cpu.ncore': '2',
                   'hw.ramSize': '2048', 'hw.lcd.width': '1080', 'hw.lcd.height': '1920', 'hw.lcd.density': '420',
                   'hw.gpu.enabled': 'yes', 'hw.gpu.mode': 'auto', 'hw.keyboard': 'yes',
                   'disk.dataPartition.size': '2G', 'image.sysdir.1': str(self.sdk / image_path) + '/',
                   'tag.id': 'default', 'tag.display': 'Default', 'showDeviceFrame': 'no',
                   'fastboot.forceColdBoot': 'yes'}
        (avd / 'config.ini').write_text(''.join(f'{k}={v}\n' for k, v in options.items()))
