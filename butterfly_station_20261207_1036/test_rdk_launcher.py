"""RDK X5 离线部署包的行为测试：rdk_check.py、start_station.sh、install_rdk.sh、build_rdk_package.py。

全部离线。用例在临时目录里搭一个假的“安装包文件夹”和假的系统工具，观察脚本做了什么，
不碰真实的家目录、桌面和运行环境。运行：

    python -m unittest -v test_rdk_launcher
"""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECK = HERE / 'rdk_check.py'
LAUNCHER = HERE / 'start_station.sh'
INSTALLER = HERE / 'install_rdk.sh'
BUILD = HERE / 'build_rdk_package.py'
DESKTOP_NAME = 'ButterVox蝶舞集群工作台.desktop'
REAL_PY = sys.executable

# 假的 desktop.py：把“被谁、在哪里、带什么参数”启动记录下来，再按设定退出
STUB_APP = """import json, os, sys, time
time.sleep(float(os.environ.get('STUB_SLEEP', '0')))
print(os.environ.get('STUB_MESSAGE', ''), file=sys.stderr)
with open('stub_result.json', 'w', encoding='utf-8') as f:
    json.dump({'executable': sys.executable, 'cwd': os.getcwd(), 'argv': sys.argv[1:],
               'LD_LIBRARY_PATH': os.environ.get('LD_LIBRARY_PATH', '')}, f)
sys.exit(int(os.environ.get('STUB_EXIT', '0')))
"""

# 假的 rdk_check：按剧本逐次回答（每次用掉第一行，只剩一行时一直用它）
STUB_CHECK = """#!/bin/bash
resp="$RDK_CHECK_RESPONSES"
line=$(head -n 1 "$resp")
[ "$(wc -l < "$resp")" -gt 1 ] && { tail -n +2 "$resp" > "$resp.tmp" && mv "$resp.tmp" "$resp"; }
case "$line" in
    OK) exit 0 ;;
    MISSING*) echo "$line" ; exit 1 ;;
    *) echo "ERROR $line" ; exit 2 ;;
esac
"""


def board_env(**extra):
    """板子上的环境：PATH 里只有系统目录。"""
    env = {'HOME': os.environ['HOME'], 'USER': os.environ.get('USER', ''), 'SHELL': '/bin/bash',
           'TMPDIR': os.environ.get('TMPDIR', '/tmp'), 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', 'LANG': 'C.UTF-8'}
    env.update(extra)
    return env


def read(path):
    return path.read_text(encoding='utf-8') if path.exists() else ''


def spy(directory, name, body):
    """假的系统工具：一段 bash，可执行。"""
    path = directory / name
    path.write_text('#!/bin/bash\n' + body, encoding='utf-8')
    path.chmod(0o755)
    return path


def run_text(*command, env, timeout=60):
    """运行一个脚本并按 UTF-8 读它的输出（脚本里有中文；调用方给的环境变量可以很“裸”）。"""
    return subprocess.run([str(c) for c in command], cwd='/', stdin=subprocess.DEVNULL, capture_output=True,
                          encoding='utf-8', errors='replace', timeout=timeout, env=env)


class Station:
    """临时目录里的 butterfly_station（路径故意带空格和中文），里面是假的 desktop.py。"""

    def __init__(self, root: Path):
        self.root = root
        self.dir = root / '我的 板子' / 'butterfly_station'
        self.dir.mkdir(parents=True)
        (self.dir / 'desktop.py').write_text(STUB_APP, encoding='utf-8')
        (self.dir / 'start_station.sh').write_text(LAUNCHER.read_text(encoding='utf-8'), encoding='utf-8')

    def result(self):
        path = self.dir / 'stub_result.json'
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else None


class LauncherCase(unittest.TestCase):
    def setUp(self):
        if not LAUNCHER.exists():
            self.fail('找不到 start_station.sh')
        tmp = tempfile.mkdtemp(prefix='rdk-launcher.')
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        self.root = Path(os.path.realpath(tmp))
        self.station = Station(self.root)
        self.log = self.root / 'calls.log'
        # 启动失败时的提示：启动器把日志文本作为 $1 交给这段命令
        self.dialog = 'echo "$1" >> "%s"' % self.log

    def run_launcher(self, placed=None, *args, env=None):
        placed = placed or self.station.dir / 'start_station.sh'
        merged = board_env(STATION_PYTHON=REAL_PY, STATION_DIALOG=self.dialog, STATION_STARTUP_LIMIT='1')
        merged.update(env or {})
        return run_text('/bin/bash', placed, *args, env=merged)


class LauncherTest(LauncherCase):
    def test_runs_desktop_from_the_station_folder_with_arguments(self):
        proc = self.run_launcher(None, '--demo', '--x', env={'STUB_EXIT': '0'})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        ran = self.station.result()
        self.assertEqual(ran['argv'], ['--demo', '--x'])
        self.assertEqual(Path(ran['cwd']), self.station.dir)
        self.assertEqual(Path(ran['executable']), Path(REAL_PY))
        self.assertFalse((self.root / 'calls.log').exists(), '正常启动不该弹提示')

    def test_exits_with_the_workbench_status(self):
        proc = self.run_launcher(env={'STUB_EXIT': '4'})
        self.assertEqual(proc.returncode, 4)

    def test_adds_private_system_libs_to_the_library_path(self):
        syslibs = self.station.dir / '.vendor' / 'syslibs'
        syslibs.mkdir(parents=True)
        (syslibs / 'libxcb-cursor.so.0').write_bytes(b'x')
        proc = self.run_launcher()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.station.result()['LD_LIBRARY_PATH'], str(syslibs))

    def test_leaves_the_library_path_alone_without_private_libs(self):
        proc = self.run_launcher(env={'LD_LIBRARY_PATH': '/opt/other'})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.station.result()['LD_LIBRARY_PATH'], '/opt/other')

    def test_finds_the_station_folder_next_to_it(self):
        beside = self.station.dir.parent / 'start_station.sh'
        shutil.copyfile(LAUNCHER, beside)
        proc = self.run_launcher(placed=beside)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(Path(self.station.result()['cwd']), self.station.dir)

    def test_reports_a_startup_failure_with_the_log(self):
        message = 'ImportError: libGL.so.1: cannot open shared object file: No such file or directory'
        proc = self.run_launcher(env={'STUB_EXIT': '3', 'STUB_MESSAGE': message})
        self.assertEqual(proc.returncode, 3)
        self.assertIn(message, read(self.log), '没有把日志末尾显示给操作员')
        self.assertIn(message, read(self.station.dir / 'artifacts' / 'runtime' / 'startup.log'))

    def test_no_dialog_while_the_workbench_stays_up(self):
        proc = self.run_launcher(env={'STUB_SLEEP': '2', 'STUB_EXIT': '0'})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse(self.log.exists(), '工作台正常运行却弹了提示')

    def test_keeps_the_status_of_a_later_crash_without_a_dialog(self):
        proc = self.run_launcher(env={'STUB_SLEEP': '2', 'STUB_EXIT': '4'})
        self.assertEqual(proc.returncode, 4)
        self.assertFalse(self.log.exists(), '运行一段时间后才退出，不算启动失败')

    def test_missing_python_is_reported(self):
        proc = self.run_launcher(env={'STATION_PYTHON': '/nonexistent/python3'})
        self.assertEqual(proc.returncode, 127)
        self.assertIn('Python', proc.stdout + proc.stderr)
        self.assertFalse(self.log.exists())
        self.assertIsNone(self.station.result())


class Package:
    """临时目录里的假安装包：RDK 文件夹（带空格和中文）里的 butterfly_station、deps 和安装脚本。"""

    def __init__(self, root: Path):
        self.root = root
        self.dir = root / '我的 U盘' / 'RDK'
        self.station = self.dir / 'butterfly_station'
        self.station.mkdir(parents=True)
        (self.station / 'desktop.py').write_text(STUB_APP, encoding='utf-8')
        for name in ('start_station.sh', 'rdk_check.py'):
            shutil.copyfile(HERE / name, self.station / name)
        (self.station / 'icon.png').write_bytes(b'\x89PNG fake icon')
        (self.station / 'mission.local.json').write_text('{"from": "package"}', encoding='utf-8')
        for rel in ('PySide6/QtCore.abi3.so', 'PySide6/Qt/plugins/platforms/libqxcb.so'):
            path = self.station / '.vendor' / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'fake elf')
        self.deps = self.dir / 'deps'
        self.deps.mkdir()
        for soname in ('libxcb-cursor.so.0', 'libxcb-image.so.0'):
            (self.deps / soname).write_bytes(b'fake ' + soname.encode())
        (self.deps / 'fonts').mkdir()
        (self.deps / 'fonts' / 'wqy-microhei.ttc').write_bytes(b'fake font')
        shutil.copyfile(INSTALLER, self.dir / 'install_rdk.sh')

    def with_mission(self, text):
        (self.station / 'mission.local.json').write_text(text, encoding='utf-8')


class InstallerCase(unittest.TestCase):
    def setUp(self):
        if not INSTALLER.exists():
            self.fail('找不到 install_rdk.sh')
        tmp = tempfile.mkdtemp(prefix='rdk-installer.')
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        self.root = Path(os.path.realpath(tmp))
        self.home = self.root / 'home' / 'sunrise'
        self.home.mkdir(parents=True)
        self.desktop = self.home / 'Desktop'
        self.pkg = Package(self.root)
        self.bin = self.root / 'fake-bin'
        self.bin.mkdir()
        self.responses = self.root / 'check.responses'
        self.responses.write_text('OK\n', encoding='utf-8')
        self.log = self.root / 'calls.log'
        # 假的 python3：只有 rdk_check.py 被换成剧本，其余原样交给真解释器
        spy(self.bin, 'python3', """for a in "$@"; do
    case "$a" in
        *rdk_check.py) shift; exec /bin/bash "%s" "$@" ;;
    esac
done
[ "${RDK_FAKE_OLD_PY:-}" = 1 ] && [ "$1" = -c ] && exit 1
if [ "${RDK_FAKE_SMOKE_FAIL:-}" = 1 ] && [ "$2" = --help ]; then
    echo "ImportError: libGL.so.1: cannot open shared object file" >&2; exit 1
fi
exec "%s" "$@"
""" % (self.root / 'check.sh', REAL_PY))
        (self.root / 'check.sh').write_text(STUB_CHECK, encoding='utf-8')
        self.installed = self.root / 'installed' / 'butterfly_station'
        # 假的 sudo：记下调用，再原样执行（板子上 sunrise 是免密 sudo）
        spy(self.bin, 'sudo', 'echo "sudo $*" >> "%s"\nexec "$@"\n' % self.log)

    def install(self, **env):
        merged = board_env(HOME=str(self.home), USER='sunrise', PATH='%s:/usr/bin:/bin:/usr/sbin:/sbin' % self.bin,
                           RDK_INSTALL_DIR=str(self.installed), RDK_DESKTOP_DIR=str(self.desktop),
                           RDK_CHECK_RESPONSES=str(self.responses))
        merged.update(env)
        return run_text('/bin/bash', self.pkg.dir / 'install_rdk.sh', env=merged, timeout=120)

    def assert_installed(self):
        for rel in ('desktop.py', 'start_station.sh', 'icon.png', '.vendor/PySide6/QtCore.abi3.so',
                    '.vendor/PySide6/Qt/plugins/platforms/libqxcb.so', 'mission.local.json'):
            self.assertTrue((self.installed / rel).exists(), '没有装上 ' + rel)

    def fake_groups(self, groups):
        spy(self.bin, 'id', '[ "$1" = -nG ] && { echo "%s"; exit 0; }\necho sunrise\n' % groups)
        spy(self.bin, 'usermod', 'echo "usermod $*" >> "%s"\n' % self.log)

    def fake_fonts(self, has_chinese):
        spy(self.bin, 'fc-list', '[ "${1:-}" = :lang=zh ] && { %s; exit 0; }\necho "/fonts/a.ttf: a\n"'
            % ('echo "/fonts/cjk.ttc: WenQuanYi"' if has_chinese else 'exit 1'))
        spy(self.bin, 'fc-cache', 'echo "fc-cache $*" >> "%s"\n' % self.log)


class InstallerTest(InstallerCase):
    def test_installs_into_home_and_creates_the_desktop_icon(self):
        self.fake_groups('sunrise dialout'); self.fake_fonts(has_chinese=True)
        proc = self.install()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assert_installed()
        icon = self.desktop / DESKTOP_NAME
        self.assertTrue(icon.exists(), '桌面上没有启动器')
        self.assertTrue(os.access(icon, os.X_OK), '启动器没有执行位，双击不会运行')
        text = read(icon)
        self.assertIn('Exec=%s/start_station.sh' % self.installed, text)
        self.assertIn('Icon=%s/icon.png' % self.installed, text)
        self.assertIn('Name=ButterVox蝶舞集群工作台', text)
        self.assertTrue((self.home / '.local' / 'share' / 'applications' / DESKTOP_NAME).exists(), '应用菜单里没有启动器')
        self.assertFalse((self.installed / '.vendor' / 'syslibs').exists(), '系统不缺库却建了私有库目录')

    def test_reinstall_keeps_the_mission_edited_on_the_board(self):
        self.fake_groups('sunrise dialout'); self.fake_fonts(has_chinese=True)
        self.assertEqual(self.install().returncode, 0)
        (self.installed / 'mission.local.json').write_text('{"from": "board"}', encoding='utf-8')
        self.pkg.with_mission('{"from": "newer package"}')
        (self.pkg.station / 'desktop.py').write_text(STUB_APP + '# newer\n', encoding='utf-8')
        proc = self.install()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual((self.installed / 'mission.local.json').read_text(encoding='utf-8'), '{"from": "board"}')
        self.assertTrue((self.installed / 'desktop.py').read_text(encoding='utf-8').endswith('# newer\n'), '程序没有更新')

    def test_copies_the_system_libraries_the_board_lacks(self):
        self.fake_groups('sunrise dialout'); self.fake_fonts(has_chinese=True)
        self.responses.write_text('MISSING libxcb-cursor.so.0\nMISSING libxcb-image.so.0\nOK\n', encoding='utf-8')
        proc = self.install()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        syslibs = self.installed / '.vendor' / 'syslibs'
        self.assertEqual((syslibs / 'libxcb-cursor.so.0').read_bytes(), b'fake libxcb-cursor.so.0')
        self.assertEqual((syslibs / 'libxcb-image.so.0').read_bytes(), b'fake libxcb-image.so.0')
        self.assertEqual(len(list(syslibs.iterdir())), 2, '复制了系统并不缺的库')
        self.assertIn('libxcb-cursor.so.0', proc.stdout)

    def test_stops_when_a_missing_library_is_not_bundled(self):
        self.fake_groups('sunrise dialout'); self.fake_fonts(has_chinese=True)
        self.responses.write_text('MISSING libweird.so.9\n', encoding='utf-8')
        proc = self.install()
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('libweird.so.9', proc.stdout + proc.stderr)
        self.assertFalse((self.desktop / DESKTOP_NAME).exists(), '装不上却留下了桌面图标')

    def test_stops_when_the_bundled_runtime_is_broken(self):
        self.fake_groups('sunrise dialout'); self.fake_fonts(has_chinese=True)
        self.responses.write_text('PySide6/QtCore.abi3.so: file too short\n', encoding='utf-8')
        proc = self.install()
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('QtCore.abi3.so', proc.stdout + proc.stderr)
        self.assertFalse((self.desktop / DESKTOP_NAME).exists())

    def test_refuses_a_python_older_than_39(self):
        proc = self.install(RDK_FAKE_OLD_PY='1')
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('Python 3.9', proc.stdout + proc.stderr)
        self.assertFalse(self.installed.exists())

    def test_shows_why_the_smoke_test_failed(self):
        self.fake_groups('sunrise dialout'); self.fake_fonts(has_chinese=True)
        proc = self.install(RDK_FAKE_SMOKE_FAIL='1')
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('libGL.so.1', proc.stdout + proc.stderr)
        self.assertFalse((self.desktop / DESKTOP_NAME).exists())

    def test_adds_dialout_only_when_missing(self):
        self.fake_groups('sunrise adm'); self.fake_fonts(has_chinese=True)
        self.assertEqual(self.install().returncode, 0)
        self.assertIn('usermod -aG dialout sunrise', read(self.log))
        self.assertIn('sudo usermod -aG dialout sunrise', read(self.log))
        self.fake_groups('sunrise dialout')
        self.log.unlink()
        self.assertEqual(self.install().returncode, 0)
        self.assertNotIn('usermod', read(self.log), '已经在 dialout 组却又加了一次')

    def test_installs_the_bundled_chinese_font_only_when_needed(self):
        self.fake_groups('sunrise dialout'); self.fake_fonts(has_chinese=False)
        proc = self.install()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        fonts = self.home / '.local' / 'share' / 'fonts'
        self.assertEqual([p.name for p in fonts.iterdir()], ['wqy-microhei.ttc'])
        self.assertIn('fc-cache -f', read(self.log))
        self.log.unlink()
        self.fake_fonts(has_chinese=True)
        self.assertEqual(self.install().returncode, 0)
        self.assertNotIn('fc-cache', read(self.log), '已经有中文字体却重复安装')


class CheckTest(unittest.TestCase):
    def setUp(self):
        if not CHECK.exists():
            self.fail('找不到 rdk_check.py')

    def module(self):
        sys.path.insert(0, str(HERE))
        import rdk_check
        return rdk_check

    def test_reads_the_missing_library_out_of_a_loader_error(self):
        rdk_check = self.module()
        line = 'libxcb-cursor.so.0: cannot open shared object file: No such file or directory'
        self.assertEqual(rdk_check.missing_sonames('Traceback\nImportError: %s\n%s\n' % (line, line)), ['libxcb-cursor.so.0'])
        self.assertEqual(rdk_check.missing_sonames('libGL.so.1.2.3: cannot open shared object file: No such file or directory'), ['libGL.so.1.2.3'])
        self.assertEqual(rdk_check.missing_sonames('OSError: /x/libqxcb.so: file too short'), [])
        self.assertEqual(rdk_check.missing_sonames(''), [])

    def test_reports_a_file_it_cannot_load_as_an_error(self):
        rdk_check = self.module()
        with tempfile.TemporaryDirectory() as d:
            vendor = Path(d)
            for rel in rdk_check.BUNDLED:
                path = vendor / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'not an elf')
            missing, errors = rdk_check.probe(vendor)
            self.assertEqual(missing, [])
            self.assertEqual(len(errors), len(rdk_check.BUNDLED))
            self.assertTrue(all(rel in text for rel, text in zip(rdk_check.BUNDLED, errors)), errors)

    def test_reports_a_bundled_file_that_is_missing(self):
        rdk_check = self.module()
        with tempfile.TemporaryDirectory() as d:
            vendor = Path(d)
            missing, errors = rdk_check.probe(vendor)
            self.assertEqual(missing, [])
            self.assertTrue(all(rel in text for rel, text in zip(rdk_check.BUNDLED, errors)), errors)
            proc = run_text(REAL_PY, CHECK, d, env=board_env())
            self.assertEqual(proc.returncode, 1)
            self.assertTrue(proc.stdout.startswith('ERROR '), proc.stdout)


class IconTest(unittest.TestCase):
    """桌面图标用的蝴蝶标记：任何尺寸都画得出来，就是侧栏里那一只。"""

    @classmethod
    def setUpClass(cls):
        if not (HERE / 'desktop.py').exists():
            raise unittest.SkipTest('找不到 desktop.py')
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

    def test_butterfly_logo_renders_at_any_size(self):
        from PySide6.QtGui import QColor, QImage, QGuiApplication, QPainter, QPen
        import desktop
        app = QGuiApplication.instance() or QGuiApplication([])   # noqa: F841  (画图前要有它)
        painted = {}
        for size in (22, 256):
            image = QImage(size, size, QImage.Format_ARGB32)
            image.fill(QColor(0, 0, 0, 0))
            painter = QPainter(image)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor('#627087'), 1.6))
            desktop.butterfly_logo(painter, size)
            painter.end()
            painted[size] = sum(1 for y in range(size) for x in range(size) if image.pixelColor(x, y).alpha() > 0)
        self.assertGreater(painted[22], 0, '22 px 下什么都没画出来')
        self.assertGreater(painted[256], painted[22] * 4, '256 px 下没有按比例放大')


class PackageTest(unittest.TestCase):
    """build_rdk_package.py 里离线可测的部分：读 .deb、处理输出文件夹。用系统自带的 ar 和 tar 现造小包。"""

    def setUp(self):
        if not BUILD.exists():
            self.fail('找不到 build_rdk_package.py')
        tmp = tempfile.mkdtemp(prefix='rdk-package.')
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        self.root = Path(os.path.realpath(tmp))

    def module(self):
        sys.path.insert(0, str(HERE))
        import build_rdk_package
        return build_rdk_package

    def make_deb(self, files):
        """一个 Ubuntu 软件包的结构：ar 归档里放 debian-binary、control.tar.gz、data.tar.xz。
        files：{路径: ('file', 内容) 或 ('link', 链接目标)}。"""
        folder = self.root / 'deb'
        folder.mkdir(exist_ok=True)
        (folder / 'debian-binary').write_bytes(b'2.0\n')
        with tarfile.open(folder / 'control.tar.gz', 'w:gz') as tar:
            info = tarfile.TarInfo('./control'); info.size = 7
            tar.addfile(info, io.BytesIO(b'Package'))
        with tarfile.open(folder / 'data.tar.xz', 'w:xz') as tar:
            for name, (kind, payload) in files.items():
                info = tarfile.TarInfo(name)
                if kind == 'link':
                    info.type = tarfile.SYMTYPE; info.linkname = payload
                    tar.addfile(info)
                else:
                    info.size = len(payload); tar.addfile(info, io.BytesIO(payload))
        deb = folder / 'libx.deb'
        subprocess.run(['ar', 'rc', str(deb), 'debian-binary', 'control.tar.gz', 'data.tar.xz'],
                       cwd=folder, check=True, capture_output=True)
        return deb.read_bytes()

    def test_reads_a_member_out_of_a_deb_archive(self):
        build = self.module()
        deb = self.make_deb({'./usr/lib/aarch64-linux-gnu/libx.so.0.1.0': ('file', b'ELFX')})
        members = build.ar_members(deb)
        self.assertEqual(members['debian-binary'], b'2.0\n')
        self.assertEqual(sorted(members), ['control.tar.gz', 'data.tar.xz', 'debian-binary'])
        self.assertEqual(build.ar_member(deb, 'control.tar.gz'), members['control.tar.gz'])
        with self.assertRaises(KeyError):
            build.ar_member(deb, 'nope.tar')

    def test_resolves_the_library_behind_a_symlink(self):
        build = self.module()
        lib = './usr/lib/aarch64-linux-gnu/'
        deb = self.make_deb({
            lib + 'libx.so.0.1.0': ('file', b'ELFX'),
            lib + 'libx.so.0': ('link', 'libx.so.0.1.0'),                 # 相对链接：板子上按这个名字找库
            lib + 'liby.so.1': ('link', '/usr/lib/aarch64-linux-gnu/liby.so.1.2'),   # 绝对链接
            lib + 'liby.so.1.2': ('file', b'ELFY'),
            './usr/share/doc/libx/copyright': ('file', b'(c)'),
            './usr/bin/tool': ('file', b'#!/bin/sh'),
        })
        self.assertEqual(build.deb_library_files(deb), {'libx.so.0': b'ELFX', 'libx.so.0.1.0': b'ELFX', 'liby.so.1': b'ELFY', 'liby.so.1.2': b'ELFY'})

    def test_refuses_to_empty_a_folder_that_is_not_ours(self):
        build = self.module()
        out = self.root / 'Desktop' / 'RDK'
        self.assertEqual(build.prepare_output(out), out.resolve())        # 不存在：建出来
        (out / 'keep.txt').write_text('mine', encoding='utf-8')
        with self.assertRaises(SystemExit):
            build.prepare_output(out)                                       # 不是本脚本生成的，停手
        self.assertTrue((out / 'keep.txt').exists())
        (out / '.rdk-package.json').write_text('{}', encoding='utf-8')
        build.prepare_output(out)                                           # 自己生成的：清空重建
        self.assertEqual(list(out.iterdir()), [])


@unittest.skipUnless(os.environ.get('RDK_PACKAGE'), '要对真实构建出的 RDK 文件夹演练安装，设 RDK_PACKAGE=<文件夹路径> 再运行')
class RealPackageInstallerTest(InstallerCase):
    """把真实构建出的 RDK 文件夹当成安装包，在沙盒里装一遍。

    板子专用的部分仍然是假的（rdk_check 按剧本回答、没有 dialout 组）；但复制的是真实的
    254 MB 运行库，试运行和启动器跑的是真实的 desktop.py。
    """

    def setUp(self):
        super().setUp()
        real = Path(os.environ['RDK_PACKAGE']).expanduser().resolve()

        class RealPackage:
            dir, station = real, real / 'butterfly_station'
        self.pkg = RealPackage()

    def test_real_package_installs_and_the_real_desktop_py_starts(self):
        self.fake_groups('sunrise dialout'); self.fake_fonts(has_chinese=True)
        proc = self.install()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assert_installed()
        self.assertTrue(os.access(self.desktop / DESKTOP_NAME, os.X_OK))
        self.assertTrue((self.installed / 'desktop.py').read_text(encoding='utf-8').startswith('"""Qt workbench'))
        self.assertGreater(len(list((self.installed / '.vendor' / 'PySide6').iterdir())), 50)
        self.assertEqual(sorted(p.name for p in (self.installed / 'artifacts').glob('*')), [], '不应把 artifacts 拷过去')

    def test_real_launcher_runs_the_real_desktop_py(self):
        self.fake_groups('sunrise dialout'); self.fake_fonts(has_chinese=True)
        self.assertEqual(self.install().returncode, 0)
        env = board_env(STATION_PYTHON=REAL_PY, STATION_DIALOG='echo "$1" >> "%s"' % self.log,
                        STATION_STARTUP_LIMIT='1')
        proc = run_text('/bin/bash', self.installed / 'start_station.sh', '--help', env=env)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse(self.log.exists(), '正常退出却弹了提示')


if __name__ == '__main__':
    unittest.main()
