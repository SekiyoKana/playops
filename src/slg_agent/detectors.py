"""Install and verify the pinned local YOLO model after explicit consent.

The plugin uses ONNX Runtime for inference and publishes downloaded weights only
after checksum and inference validation. Custom ONNX discovery remains available
for callers that explicitly supply their own detector configuration.
"""
from __future__ import annotations

import json
import os
import hashlib
import subprocess
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from filelock import FileLock

from .errors import ConfigError

DETECTOR_DIR = 'detectors'
LABEL_FILE_NAMES = ('labels.txt', 'labels.json', 'names.txt')
MODEL = dict(
    id='omniparser-icon-detect', name='OmniParser YOLOv8 图标检测模型',
    filename='omniparser-icon-detect.onnx', labels='icon', engine='onnxruntime',
    revision='c85c12777c40d51f22246579d37eef1126f3c311',
    url='https://huggingface.co/onnx-community/OmniParser-icon_detect/resolve/'
        'c85c12777c40d51f22246579d37eef1126f3c311/onnx/model.onnx',
    bytes=12136163,
    sha256='199626646b896fc40be49f30185f8c03a7ad066c24cb9ab73c17d0c6f3521f2c',
    source='https://huggingface.co/onnx-community/OmniParser-icon_detect',
)
_VERIFIED = set()
_VERIFY_LOCK = threading.RLock()


def directory(runtime) -> Path:
    folder = Path(runtime) / DETECTOR_DIR
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def dependencies() -> dict:
    try:
        import cv2
        import numpy
        import onnxruntime
        return {'ok': True, 'opencv': cv2.__version__, 'numpy': numpy.__version__,
                'onnxruntime': onnxruntime.__version__, 'error': None}
    except ImportError as exc:
        return {'ok': False, 'opencv': '', 'numpy': '', 'error': str(exc)}


def _labels_beside(model: Path) -> str:
    for name in LABEL_FILE_NAMES:
        for candidate in (model.with_name(model.stem + '-' + name), model.parent / name):
            if not candidate.is_file():
                continue
            try:
                text = candidate.read_text(encoding='utf-8').strip()
            except OSError:
                continue
            if name.endswith('.json'):
                try:
                    data = json.loads(text)
                except ValueError:
                    continue
                if isinstance(data, list):
                    return ', '.join(str(item) for item in data)
                if isinstance(data, dict):
                    values = [data[key] for key in sorted(data, key=lambda k: str(k))]
                    return ', '.join(str(item) for item in values)
                continue
            if text:
                return ', '.join(part.strip() for part in text.replace('\n', ',').split(',') if part.strip())
    return ''


def discover(runtime=None, folder=None) -> dict | None:
    """Newest ONNX file in the detector folder, with labels from a sidecar if present."""
    try:
        root = Path(folder) if folder else directory(runtime)
    except (OSError, TypeError):
        return None
    if not root.is_dir():
        return None
    models = sorted((path for path in root.glob('*.onnx') if path.is_file()),
                    key=lambda path: path.stat().st_mtime, reverse=True)
    if not models:
        return None
    model = models[0]
    return {'path': str(model), 'name': model.name, 'labels': _labels_beside(model),
            'bytes': model.stat().st_size}


def model_session(path):
    import onnxruntime as ort
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    return ort.InferenceSession(str(path), sess_options=options, providers=['CPUExecutionProvider'])


def verify_model(path):
    """Verify the pinned artifact and a real CPU inference before enabling it."""
    import numpy as np
    path = Path(path)
    stat = path.stat()
    key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
    with _VERIFY_LOCK:
        if key in _VERIFIED:
            return
        if stat.st_size != MODEL['bytes']:
            raise ConfigError('YOLO 模型文件大小不符，请重新安装')
        checksum = hashlib.sha256()
        with path.open('rb') as source:
            while block := source.read(1024 * 1024):
                checksum.update(block)
        if checksum.hexdigest() != MODEL['sha256']:
            raise ConfigError('YOLO 模型校验失败，请重新安装')
        try:
            session = model_session(path)
            inputs = session.get_inputs()
            if len(inputs) != 1 or inputs[0].type != 'tensor(float)':
                raise ValueError('unexpected input')
            output = session.run(None, {inputs[0].name: np.zeros((1, 3, 640, 640), np.float32)})[0]
            if output.shape != (1, 5, 8400) or not np.isfinite(output).all():
                raise ValueError('unexpected output')
        except Exception as exc:
            raise ConfigError('YOLO 模型推理验证失败，请重试安装') from exc
        _VERIFIED.add(key)


def installed_model(runtime):
    path = directory(runtime) / MODEL['filename']
    if not path.is_file():
        return None
    verify_model(path)
    return dict(MODEL, path=str(path.resolve()))


def status(runtime) -> dict:
    deps = dependencies()
    model, error = None, None
    if deps['ok']:
        try:
            model = installed_model(runtime)
        except (ConfigError, OSError) as exc:
            error = str(exc)
    return {'ready': bool(deps['ok'] and model), 'deps': deps, 'model': model,
            'available_model': dict(MODEL), 'error': error,
            'directory': str(Path(runtime) / DETECTOR_DIR),
            'source': 'yolo' if model else 'none'}


def _install_extra(root=None) -> tuple[bool, str]:
    """Install the optional vision extra with uv when available, else pip."""
    python = sys.executable
    commands = []
    if root:
        target = f'{Path(root)}[vision]'
        commands.append([python, '-m', 'pip', 'install', '-e', target])
        if _which('uv'):
            commands.insert(0, ['uv', 'pip', 'install', '--python', python, '-e', target])
    else:
        commands.append([python, '-m', 'pip', 'install', 'opencv-python-headless>=4.9,<5',
                         'numpy>=1.26,<3', 'onnxruntime>=1.20,<2'])
        if _which('uv'):
            commands.insert(0, ['uv', 'pip', 'install', '--python', python,
                                'opencv-python-headless>=4.9,<5', 'numpy>=1.26,<3', 'onnxruntime>=1.20,<2'])
    problems = []
    for command in commands:
        try:
            result = subprocess.run(command, capture_output=True, timeout=600)
        except (OSError, subprocess.TimeoutExpired) as exc:
            problems.append(str(exc))
            continue
        if result.returncode == 0:
            return True, ''
        detail = (result.stderr or result.stdout).decode(errors='replace').strip()[-400:]
        problems.append(detail or f'退出码 {result.returncode}')
    return False, '；'.join(part for part in problems if part)[:800]


def _which(name: str) -> str | None:
    from shutil import which
    return which(name)


def _download(destination, progress):
    count, checksum = 0, hashlib.sha256()
    request = urllib.request.Request(MODEL['url'], headers={'User-Agent': 'PlayOps/0.2'})
    with urllib.request.urlopen(request, timeout=45) as source, destination.open('wb') as out:
        parsed = urlparse(source.url)
        host = parsed.hostname or ''
        if parsed.scheme != 'https' or not (host == 'huggingface.co' or host.endswith('.huggingface.co')
                                             or host == 'hf.co' or host.endswith('.hf.co')):
            raise ConfigError('YOLO 模型下载地址无效')
        while block := source.read(256 * 1024):
            count += len(block)
            if count > MODEL['bytes']:
                raise ConfigError('YOLO 模型下载大小超出限制')
            out.write(block)
            checksum.update(block)
            progress('正在下载 YOLO 模型', count)
    if count != MODEL['bytes'] or checksum.hexdigest() != MODEL['sha256']:
        raise ConfigError('YOLO 模型下载不完整或校验失败，请重试')


def install(runtime, root=None, progress=None) -> dict:
    """Install one pinned GUI detector; publish it only after checksum and inference checks."""
    progress = progress or (lambda phase, count: None)
    folder = directory(runtime)
    progress('正在检查推理环境', 0)
    deps = dependencies()
    if not deps['ok']:
        ok, error = _install_extra(root)
        if not ok:
            raise ConfigError('本地检测环境安装失败：' + (error or '未知原因'))
        deps = dependencies()
        if not deps['ok']:
            raise ConfigError('安装完成后仍无法加载 YOLO 推理依赖，请检查 Python 环境')
    with FileLock(str(folder / 'install.lock'), timeout=1):
        try:
            model = installed_model(runtime)
        except (ConfigError, OSError):
            model = None
        if not model:
            with tempfile.TemporaryDirectory(prefix='.install-', dir=folder) as temporary:
                stage = Path(temporary) / MODEL['filename']
                _download(stage, progress)
                progress('正在校验 YOLO 模型并测试推理', MODEL['bytes'])
                verify_model(stage)
                os.replace(stage, folder / MODEL['filename'])
            model = installed_model(runtime)
    return dict(status='ready', ready=True, deps=deps, model=model,
                available_model=dict(MODEL), directory=str(folder), source='yolo',
                hint='YOLO 模型已安装并通过推理验证，可启用视觉候选框')


class DetectorPlugin:
    def __init__(self, runtime, root=None):
        self.runtime, self.root = Path(runtime), root
        self.lock = threading.RLock()
        self.thread = None
        self.state, self.phase, self.error = 'not_installed', '', None
        self.downloaded = 0

    def status(self):
        result = status(self.runtime)
        with self.lock:
            result.update(status='ready' if result['ready'] else self.state,
                          phase=self.phase, error=self.error or result['error'],
                          downloaded_bytes=self.downloaded, total_bytes=MODEL['bytes'],
                          progress=round(self.downloaded / MODEL['bytes'] * 100, 1))
        return result

    def require_model(self):
        result = self.status()
        if not result['ready']:
            raise ConfigError('启用 YOLO 视觉候选框前必须安装模型，请在插件管理中确认下载')
        return result['model']

    def start(self, accepted):
        if accepted is not True:
            raise ConfigError('请先确认下载并安装 YOLO 模型')
        with self.lock:
            result = self.status()
            if result['ready'] or self.state == 'installing':
                return result
            self.state, self.phase, self.error = 'installing', '正在准备 YOLO 模型安装', None
            self.downloaded = 0
            self.thread = threading.Thread(target=self._install, daemon=True, name='yolo-model-install')
            self.thread.start()
            return self.status()

    def _progress(self, phase, count):
        with self.lock:
            self.phase, self.downloaded = phase, count

    def _install(self):
        try:
            install(self.runtime, self.root, self._progress)
            with self.lock:
                self.state, self.phase, self.error = 'ready', 'YOLO 模型安装完成', None
                self.downloaded = MODEL['bytes']
        except Exception as exc:
            with self.lock:
                self.state, self.phase = 'failed', 'YOLO 模型安装失败'
                self.error = str(exc) if isinstance(exc, ConfigError) else '模型下载或安装失败，请检查网络后重试'
