"""Assemble ~/Desktop/RDK: the workbench plus an offline Linux arm64 runtime for the RDK X5.

The board (Ubuntu 22.04, XFCE) cannot install the PySide6 this project pins: from 6.8.1 on the
arm64 wheels need a newer glibc than the board has. The newest that runs there is 6.8.0.2, so
the package carries that runtime already unpacked, together with the few system libraries the
board may lack and an installer that puts a launcher on the desktop. Nothing on the board needs
internet or pip.

    .venv_mac/bin/python build_rdk_package.py              # rebuilds ~/Desktop/RDK
    .venv_mac/bin/python build_rdk_package.py --out DIR    # build somewhere else

Every download is checked against its published SHA-256 and cached in .rdk-cache/. Only a folder
that holds a .rdk-package.json marker is emptied first; anything else found there stops the build.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import posixpath
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
import venv
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / '.rdk-cache'
MARKER = '.rdk-package.json'
README_SOURCE = 'RDK使用说明.md'
# What goes into <RDK>/butterfly_station: the program, its configuration and the Linux launcher.
STATION_FILES = ('*.py', '*.md', 'requirements.txt', '.gitignore', 'mission.local.json', 'start_station.sh')
STATION_DIRS = ('examples', 'gateway_bridge', 'ui_v2')

# Linux arm64 wheels for the board, pinned with the SHA-256 published on PyPI. PYSIDE_VERSION is
# the newest PySide6 whose arm64 wheel runs on Ubuntu 22.04 (glibc 2.35); shiboken6 is its other half.
PYSIDE_VERSION = '6.8.0.2'
PYPI_MIRRORS = ('https://pypi.tuna.tsinghua.edu.cn/packages/', 'https://files.pythonhosted.org/packages/')
WHEELS = (
    ('PySide6_Essentials-6.8.0.2-cp39-abi3-manylinux_2_31_aarch64.whl',
     '6f/ee/9023d3851054db24c28312744de8bdb80dcf8de20bd583b6520da416484f/',
     'cf490145d18812a6cff48b0b0afb0bfaf7066744bfbd09eb071c3323f1d6d00d'),
    ('shiboken6-6.8.0.2-cp39-abi3-manylinux_2_31_aarch64.whl',
     '13/cd/e9a6d0aa8794f777627a9fb3cffed0ac8449881b33e2325b5bcff10c36bc/',
     '1aaa8b7f9138818322ef029b2c487d1c6e00dc3f53084e62e1d11bdea47e47c2'),
    ('pyserial-3.5-py2.py3-none-any.whl',
     '07/bc/587a445451b253b285629263eb51c2d8e9bcea4fc97826266d186f96f558/',
     'c4451db6ba391ca6ca299fb3ec7bae67a5c55dde170964c7a14ceefec02f2cf0'),
)

# Ubuntu 22.04 (jammy) arm64 packages whose libraries the board may lack. install_rdk.sh copies
# a library into the workbench's own folder only when rdk_check.py reports it missing, so the
# system itself is never changed. Pinned with the SHA-256 from the archive's package index.
UBUNTU_MIRRORS = ('https://mirrors.tuna.tsinghua.edu.cn/ubuntu-ports/', 'https://mirrors.ustc.edu.cn/ubuntu-ports/',
                  'http://ports.ubuntu.com/ubuntu-ports/')
SYSTEM_PACKAGES = (
    ('libxcb-cursor0', 'pool/universe/x/xcb-util-cursor/libxcb-cursor0_0.1.1-4ubuntu1_arm64.deb',
     'cd51860d7a40be6fe72bf9f69aac60e7cf7ae70994d5a7ea3aa82dfe0232f96a'),
    ('libxcb-icccm4', 'pool/main/x/xcb-util-wm/libxcb-icccm4_0.4.1-1.1build2_arm64.deb',
     'c9717fa2b7bbf77fd013094443e9fd6254a6400951c2f322f35bbd58c5ca3a08'),
    ('libxcb-image0', 'pool/main/x/xcb-util-image/libxcb-image0_0.4.0-2_arm64.deb',
     '5a66b078bcc423768c26422db0f3acb0556d06ec8266a472a6352153600f0e42'),
    ('libxcb-keysyms1', 'pool/main/x/xcb-util-keysyms/libxcb-keysyms1_0.4.0-1build3_arm64.deb',
     'f2ccc3dbfd81b409a43a72488e1f8ac2f65e46723e71ab408d94d50a21628374'),
    ('libxcb-render-util0', 'pool/main/x/xcb-util-renderutil/libxcb-render-util0_0.3.9-1build3_arm64.deb',
     '6b6d181a909aa96287d90498a49ccfad41a9837326986936e9b53ec385e5b7e2'),
    ('libxcb-shape0', 'pool/main/libx/libxcb/libxcb-shape0_1.14-3ubuntu3_arm64.deb',
     'bcef9c3a5b2f97dd8b907cff3071e36ddf82af5bfb7a07f20fa340a401b43b66'),
    ('libxcb-xkb1', 'pool/main/libx/libxcb/libxcb-xkb1_1.14-3ubuntu3_arm64.deb',
     '2ab72c0e6ca4ace102f330a83055a7655d2ef9b00ff8abc2c217c0aed2980628'),
    ('libxcb-util1', 'pool/main/x/xcb-util/libxcb-util1_0.4.0-1build2_arm64.deb',
     'ee67ecc591a1aab0490b74adf188e1d4ed509077a1c7b84f68dc6fddeb1fb2c0'),
    ('libxcb-shm0', 'pool/main/libx/libxcb/libxcb-shm0_1.14-3ubuntu3_arm64.deb',
     '53129da6a73a040b970305e81fb63ca1ed71b14a556e5847d41086136d5331ad'),
    ('libxcb-render0', 'pool/main/libx/libxcb/libxcb-render0_1.14-3ubuntu3_arm64.deb',
     '3d2bea3a894696841d0c6fdd2d55e99d3d2e58c3bd803629f63cf9ea01e477bf'),
    ('libxkbcommon0', 'pool/main/libx/libxkbcommon/libxkbcommon0_1.4.0-1_arm64.deb',
     '451be798e301077cde9d34afe00886e6c77699b1734985c2191a7a4ba783911d'),
    ('libxkbcommon-x11-0', 'pool/main/libx/libxkbcommon/libxkbcommon-x11-0_1.4.0-1_arm64.deb',
     'a11f15cd8ecaf166f545acc2dccb0026378e467f841f1dd19248ead79f237162'),
    ('libgl1', 'pool/main/libg/libglvnd/libgl1_1.4.0-1_arm64.deb',
     '0f83135812ad3d5eeaedaf341909a544bfd751e82aaf6364d72b1441609a0b1e'),
    ('libglvnd0', 'pool/main/libg/libglvnd/libglvnd0_1.4.0-1_arm64.deb',
     '47e4a53b0b3bbf007e2e4e7efb481ec4db4d127914b0d355550092549911a99d'),
    ('libglx0', 'pool/main/libg/libglvnd/libglx0_1.4.0-1_arm64.deb',
     '8309cfbd85a511768035c6641c13120c57cb918845e9f31174691c95b24cd003'),
    ('libegl1', 'pool/main/libg/libglvnd/libegl1_1.4.0-1_arm64.deb',
     '13227c1e594d4e6457831f3ef4eb2dff2614dc65e4622f69f2de0105d0acce54'),
    ('libzstd1', 'pool/main/libz/libzstd/libzstd1_1.4.8+dfsg-3build1_arm64.deb',
     '0102eb80384c2432c4be819663341a1c4e511d05f13ec1467643696531ec6491'),
    ('libice6', 'pool/main/libi/libice/libice6_1.0.10-1build2_arm64.deb',
     '920599b77e8adf356afab48b4135f7420725f00780165b874e02dccd863424fe'),
    ('libsm6', 'pool/main/libs/libsm/libsm6_1.2.3-1build2_arm64.deb',
     '4c99ade1b4e3dc768c73a1caf10678b6070abcff77e41c8e965c6592f7cda4cf'),
    ('libx11-xcb1', 'pool/main/libx/libx11/libx11-xcb1_1.7.5-1ubuntu0.4_arm64.deb',
     'd38b7d6bbcb0d2bee9531594a213b38b4e98f54b73c5e00b75d0b79ede13d1a9'),
    # A Chinese font for boards that have none: without one the whole interface shows boxes.
    ('fonts-wqy-microhei', 'pool/universe/f/fonts-wqy-microhei/fonts-wqy-microhei_0.2.0-beta-3.1_all.deb',
     '58d0a29af79ce1fc5c63b4276065f0fce27decf6839835f3f9c2e68d9f84ca20'),
)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def prepare_output(out):
    """The folder to build into: created when absent, emptied only when we built it before."""
    out = Path(out).expanduser()
    if not out.exists():
        out.mkdir(parents=True)
    elif (out / MARKER).is_file():
        for child in out.iterdir():
            shutil.rmtree(child) if child.is_dir() and not child.is_symlink() else child.unlink()
    elif any(out.iterdir()):
        raise SystemExit('%s 里已经有别的文件，而且不是本脚本生成的。为避免误删，请换一个输出位置（--out）。' % out)
    return out.resolve()


def download(name, path, digest, mirrors):
    """A file with exactly this SHA-256, fetched from the first mirror that has it; cached."""
    cache = CACHE / 'downloads'
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / name
    if target.exists() and sha256(target.read_bytes()) == digest:
        return target
    part = target.with_suffix(target.suffix + '.part')
    for mirror in mirrors:
        url = mirror + path + name
        try:
            with urllib.request.urlopen(url, timeout=120) as response, part.open('wb') as stream:
                shutil.copyfileobj(response, stream)
        except OSError as exc:
            print('    下载失败（%s）：%s' % (type(exc).__name__, str(exc)[:120]))
            continue
        if sha256(part.read_bytes()) == digest:
            part.replace(target)
            return target
        print('    %s 校验不符，换一个来源重试' % name)
    part.unlink(missing_ok=True)
    raise SystemExit('下载不到校验通过的 %s。请检查网络后重新运行。' % name)


def ar_members(archive):
    """{member name: bytes} of an ar archive, the container format of every .deb."""
    members, pos = {}, 8
    if archive[:8] != b'!<arch>\n':
        raise ValueError('不是 ar 归档（.deb 的外层格式）')
    while pos + 60 <= len(archive):
        name = archive[pos:pos + 16].decode('ascii', 'replace').strip()
        size = int(archive[pos + 48:pos + 58])
        members[name.rstrip('/')] = archive[pos + 60:pos + 60 + size]
        pos += 60 + size + (size % 2)
    return members


def ar_member(archive, name):
    return ar_members(archive)[name]


def ensure_zstandard():
    """The zstd decoder used for most Ubuntu 22.04 packages, installed privately on first use."""
    try:
        import zstandard
        return zstandard
    except ImportError:
        pass
    tools = CACHE / 'tools'
    site = tools / 'lib' / ('python%d.%d' % sys.version_info[:2]) / 'site-packages'
    if not (site / 'zstandard').exists():
        print('首次构建：准备读取 Ubuntu 软件包用的解压模块（zstandard），只需这一次。')
        venv.EnvBuilder(with_pip=True, clear=True).create(str(tools))
        for index in ('https://pypi.tuna.tsinghua.edu.cn/simple', None):
            command = [str(tools / 'bin' / 'pip'), 'install', '-q', '--disable-pip-version-check', 'zstandard']
            if index:
                command += ['-i', index]
            if subprocess.run(command).returncode == 0:
                break
        else:
            raise SystemExit('装不上 zstandard，读不了 Ubuntu 软件包。')
    sys.path.insert(0, str(site))
    import zstandard
    return zstandard


def deb_files(deb):
    """{path: bytes} of the regular files inside a .deb; a symbolic link yields the file it points to."""
    members = ar_members(deb)
    name = next((n for n in members if n.startswith('data.tar')), None)
    if name is None:
        raise ValueError('这个 .deb 里没有 data.tar')
    blob = members[name]
    if name.endswith('.zst'):
        blob = ensure_zstandard().ZstdDecompressor().stream_reader(io.BytesIO(blob)).read()
    files, links = {}, {}
    with tarfile.open(fileobj=io.BytesIO(blob), mode='r:*') as tar:
        for member in tar.getmembers():
            path = posixpath.normpath(member.name).lstrip('/')
            if member.isfile():
                files[path] = tar.extractfile(member).read()
            elif member.issym() and path not in links:
                target = posixpath.normpath(member.linkname.lstrip('/') if member.linkname.startswith('/')
                                            else posixpath.join(posixpath.dirname(path), member.linkname))
                links[path] = target
    for path, target in links.items():          # sonames are links: resolve them to the real file
        seen = set()
        while target in links and target not in seen:
            seen.add(target)
            target = links[target]
        if target in files:
            files[path] = files[target]
    return files


def deb_library_files(deb):
    """{library file name: bytes} of the shared libraries in a .deb, by soname and by real name."""
    return {PurePosixPath(path).name: data for path, data in deb_files(deb).items()
            if '.so' in PurePosixPath(path).name and 'lib' in PurePosixPath(path).parts[:-1]}


def unpack_wheel(wheel, dest):
    with zipfile.ZipFile(wheel) as archive:
        for name in archive.namelist():
            if name.startswith('/') or '..' in PurePosixPath(name).parts:
                raise SystemExit('%s 里有不该有的路径：%s' % (wheel.name, name))
        archive.extractall(dest)


def write_icon(path):
    """The workbench's own butterfly mark on its brand blue, 256 px, for the desktop launcher."""
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen
    sys.path.insert(0, str(ROOT))
    from desktop import butterfly_logo
    QGuiApplication.instance() or QGuiApplication([])   # noqa: F841  (painting needs it)
    size = 256
    image = QImage(size, size, QImage.Format_ARGB32)
    image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QColor(0, 0, 0, 0))          # rounded tile: no outline
    painter.setBrush(QColor('#285CE6'))
    painter.drawRoundedRect(0, 0, size - 1, size - 1, 52, 52)
    painter.setBrush(QColor('#FFFFFF'))
    painter.setPen(QPen(QColor('#FFFFFF'), 1.25))
    painter.translate(size * .13, size * .13)
    painter.scale(.74, .74)
    butterfly_logo(painter, size)
    painter.scale(size / 22, size / 22)           # butterfly_logo scales internally and restores: enter its 22-unit box
    painter.setPen(QPen(QColor('#285CE6'), 1.4))  # the body in the tile colour, so it divides the white wings
    painter.drawLine(QPointF(11, 5.5), QPointF(11, 19))
    painter.end()
    if not image.save(str(path), 'PNG'):
        raise SystemExit('写不出图标 %s' % path)
    painted = sum(1 for y in range(0, size, 4) for x in range(0, size, 4) if image.pixelColor(x, y).alpha() > 0)
    if painted < size * size // 32:
        raise SystemExit('图标几乎是空的，没有画出来：%s' % path)
    if image.pixelColor(size // 2, size // 2).name() != '#285ce6':
        raise SystemExit('图标中间的身体线没有画出来：%s' % path)


def copy_station(station):
    station.mkdir()
    copied = []
    for pattern in STATION_FILES:
        for path in sorted(ROOT.glob(pattern)):
            if path.name.startswith('build_'):
                continue                      # the build tool itself stays on the Mac
            shutil.copy2(path, station / path.name)
            copied.append(path.name)
    for name in STATION_DIRS:
        if (ROOT / name).is_dir():
            shutil.copytree(ROOT / name, station / name, ignore=shutil.ignore_patterns('__pycache__'))
            copied.append(name + '/')
    return copied


def main(argv=None):
    parser = argparse.ArgumentParser(description='组装拷到 RDK X5 上用的 RDK 文件夹。')
    parser.add_argument('--out', default=str(Path.home() / 'Desktop' / 'RDK'), help='输出文件夹（默认 ~/Desktop/RDK）')
    args = parser.parse_args(argv)
    started = time.time()
    out = prepare_output(args.out)
    station = out / 'butterfly_station'

    print('==> 复制工作台程序')
    copied = copy_station(station)
    if 'mission.local.json' not in copied:
        print('    注意：项目里没有 mission.local.json，板子上会是空白任务')
    (station / 'start_station.sh').chmod(0o755)
    shutil.copy2(ROOT / 'install_rdk.sh', out / 'install_rdk.sh')
    (out / 'install_rdk.sh').chmod(0o755)
    shutil.copy2(ROOT / README_SOURCE, out / '使用说明.md')

    print('==> 下载并解开运行库（PySide6 %s arm64）' % PYSIDE_VERSION)
    vendor = station / '.vendor'
    vendor.mkdir()
    wheels = []
    for name, path, digest in WHEELS:
        wheel = download(name, path, digest, PYPI_MIRRORS)
        unpack_wheel(wheel, vendor)
        wheels.append(dict(file=name, sha256=digest))
        print('    %s' % name)

    print('==> 提取板子可能缺的系统库和中文字体')
    deps = out / 'deps'
    deps.mkdir()
    sources, libraries = [], 0
    for name, path, digest in SYSTEM_PACKAGES:
        deb = download(path.rsplit('/', 1)[1], path.rsplit('/', 1)[0] + '/', digest, UBUNTU_MIRRORS)
        files = deb_files(deb.read_bytes())
        if name.startswith('fonts-'):
            (deps / 'fonts').mkdir(exist_ok=True)
            count = 0
            for inner, data in files.items():
                if PurePosixPath(inner).suffix in ('.ttc', '.ttf', '.otf'):
                    (deps / 'fonts' / PurePosixPath(inner).name).write_bytes(data)
                    count += 1
        else:
            count = 0
            for soname, data in deb_library_files(deb.read_bytes()).items():
                (deps / soname).write_bytes(data)
                count += 1
        libraries += count
        sources.append('%s  %s  sha256=%s  (%d 个文件)' % (name, path.rsplit('/', 1)[1], digest, count))
    (deps / 'SOURCES.txt').write_text(
        'deps/ 里的文件取自 Ubuntu 22.04（jammy）arm64 官方软件包，只提取文件、不安装软件包。\n'
        '安装脚本只在板子系统缺少对应库时，才把库复制到 ~/butterfly_station/.vendor/syslibs/。\n\n'
        + '\n'.join(sources) + '\n', encoding='utf-8')

    print('==> 画桌面图标')
    write_icon(station / 'icon.png')

    check_package(out)

    summary = dict(built=time.strftime('%Y-%m-%d %H:%M:%S'), pyside=PYSIDE_VERSION, wheels=wheels,
                   station_files=copied, bundled_libraries=libraries)
    (out / MARKER).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')

    total = sum(p.stat().st_size for p in out.rglob('*') if p.is_file())
    print()
    print('完成：%s' % out)
    print('    程序文件 %d 项，运行库 %d 个，随包系统库 %d 个，共 %.0f MB，用时 %.0f 秒'
          % (len(copied), len(wheels), libraries, total / 1e6, time.time() - started))


def check_package(out):
    """Stop before anyone copies a broken folder."""
    sys.path.insert(0, str(ROOT))
    import rdk_check
    station = out / 'butterfly_station'
    for name in ('desktop.py', 'start_station.sh', 'rdk_check.py', 'icon.png', 'mission.local.json', 'flight.py'):
        if not (station / name).is_file():
            raise SystemExit('安装包不完整：缺少 butterfly_station/%s' % name)
    for name in ('install_rdk.sh', '使用说明.md', 'deps/SOURCES.txt'):
        if not (out / name).is_file():
            raise SystemExit('安装包不完整：缺少 %s' % name)
    for rel in rdk_check.BUNDLED:
        if not (station / '.vendor' / rel).is_file():
            raise SystemExit('运行库不完整：.vendor/%s 不存在' % rel)
    if not (station / '.vendor' / 'serial' / '__init__.py').is_file():
        raise SystemExit('运行库不完整：.vendor/serial 不存在')
    if len(list((out / 'deps' / 'fonts').iterdir())) == 0:
        raise SystemExit('安装包不完整：deps/fonts 是空的')


if __name__ == '__main__':
    main()
