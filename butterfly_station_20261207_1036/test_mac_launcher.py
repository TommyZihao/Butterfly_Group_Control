"""Mac启动工作台.command 的行为测试。

不联网的用例默认运行；需要下载依赖、启动真实界面的用例要这样才会执行：

    STATION_LAUNCHER_NET=1 python -m unittest -v test_mac_launcher

用例在临时目录里复制启动器、放假的 desktop.py 来观察启动器的行为，不改真实的运行环境。
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAUNCHER = HERE / 'Mac启动工作台.command'
REAL_VENV = HERE / '.venv_mac'  # 本机已装好的环境，用来充当“环境完好”的样例
SYSTEM_PY = '/usr/bin/python3'
NET = os.environ.get('STATION_LAUNCHER_NET') == '1'

# 假的 desktop.py：把“被谁、在哪里、带什么参数”启动记录下来，再按指定退出码退出
STUB_APP = """import json, os, sys
with open('stub_result.json', 'w', encoding='utf-8') as f:
    json.dump({'executable': sys.executable, 'cwd': os.getcwd(), 'argv': sys.argv[1:]}, f)
sys.exit(int(os.environ.get('STUB_EXIT', '0')))
"""


def calls(log):
    """假工具的调用记录（没被调用过就是空串）。"""
    return log.read_text(encoding='utf-8') if log.exists() else ''


def double_click_env():
    """双击 .command 时系统给的环境：PATH 里只有系统目录、不设 LANG（比真实情况更苛刻）。"""
    return {'HOME': os.environ['HOME'], 'USER': os.environ.get('USER', ''), 'SHELL': '/bin/zsh',
            'TMPDIR': os.environ.get('TMPDIR', '/tmp'), 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin'}


class Sandbox:
    """临时目录里的“我的 项目/butterfly_station”，路径故意带空格和中文。"""

    def __init__(self):
        self.tmp = tempfile.mkdtemp(prefix='launcher-test.')
        self.root = Path(os.path.realpath(self.tmp))
        self.station = self.root / '我的 项目' / 'butterfly_station'
        self.station.mkdir(parents=True)
        (self.station / 'desktop.py').write_text(STUB_APP, encoding='utf-8')

    def clone_good_env(self):
        """把本机装好的 .venv_mac 克隆进临时项目（APFS 克隆，不占空间），充当“环境完好”。"""
        python = REAL_VENV / 'bin' / 'python'
        if not python.exists() or subprocess.run([str(python), '-c', 'import PySide6.QtWidgets, serial'],
                                                 capture_output=True).returncode != 0:
            raise unittest.SkipTest('本机 butterfly_station/.venv_mac 不可用')
        venv = self.station / '.venv_mac'
        if subprocess.run(['cp', '-Rc', str(REAL_VENV), str(venv)]).returncode != 0:
            shutil.rmtree(venv, ignore_errors=True)
            shutil.copytree(REAL_VENV, venv, symlinks=True)
        return venv

    def install_launcher(self, beside=False):
        target = (self.root / '我的 项目' / 'Mac 启动器 copy.command') if beside else (self.station / LAUNCHER.name)
        shutil.copyfile(LAUNCHER, target)
        target.chmod(0o755)
        return target

    def run(self, launcher, *args, env=None, timeout=240, double_click=False):
        merged = double_click_env() if double_click else dict(os.environ)
        merged.update(env or {})
        return subprocess.run([str(launcher), *args], cwd='/', stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=timeout, env=merged)

    def venv_python(self):
        return self.station / '.venv_mac' / 'bin' / 'python'

    def result(self):
        path = self.station / 'stub_result.json'
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else None

    def cleanup(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class LauncherCase(unittest.TestCase):
    """所有用例共用的设施：临时项目、假系统工具、加载启动器的办法。"""

    def setUp(self):
        if not LAUNCHER.exists():
            self.fail('找不到 Mac启动工作台.command')
        self.sb = Sandbox()
        self.addCleanup(self.sb.cleanup)

    def require_system_python(self):
        """用到 Apple 自带 Python 的用例：没有命令行开发者工具就跳过（不去碰会弹安装窗的占位程序）。"""
        if subprocess.run(['/usr/bin/xcode-select', '-p'], capture_output=True).returncode != 0:
            raise unittest.SkipTest('本机没有 Apple 命令行开发者工具')

    def assert_rebuilds(self):
        """这里故意断网（下载不了依赖）：重建环境、说明原因、非零退出，并且不启动工作台。"""
        launcher = self.sb.install_launcher()
        proc = self.sb.run(launcher, env={'PIP_NO_INDEX': '1'})
        output = proc.stdout + proc.stderr
        self.assertNotEqual(proc.returncode, 0, output)
        self.assertIsNone(self.sb.result(), '环境没装好却启动了工作台')
        self.assertNotEqual(proc.stdout.strip(), '', '没有说明原因')
        venv = self.sb.station / '.venv_mac'
        self.assertTrue((venv / 'pyvenv.cfg').exists() and self.sb.venv_python().exists(), '没有重建环境')
        self.assertFalse((venv / 'keep-me').exists(), '旧环境没有被清掉')

    def make_fake_bin(self, tools_installed, python_exit):
        """假的系统工具目录：xcode-select 和几个 python3 都只把参数记进 .log，再按设定退出。"""
        fake = self.sb.root / 'fake-bin'
        fake.mkdir()

        def spy(name, body):
            path = fake / name
            path.write_text('#!/bin/bash\n' + body, encoding='utf-8')
            path.chmod(0o755)

        spy('xcode-select', 'echo "$@" >> "%s"\n[ "$1" = -p ] && exit %d\nexit 0\n'
            % (fake / 'xcode-select.log', 0 if tools_installed else 2))
        spy('python3', 'echo "$@" >> "%s"\nexit %d\n' % (fake / 'python3.log', python_exit))
        spy('system-python3', 'echo "$@" >> "%s"\nexit 1\n' % (fake / 'system-python3.log'))
        spy('clt-python3', 'echo "$@" >> "%s"\nexit 0\n' % (fake / 'clt-python3.log'))
        return fake

    def source_and_run(self, fake=None, **overrides):
        """把沙盒里的启动器当函数库加载（可把系统工具换成假的、改启动器里的设置），再执行 main。"""
        launcher = self.sb.install_launcher()
        env = dict(os.environ)
        if fake is not None:
            env['PATH'] = '%s:/usr/bin:/bin' % fake
            overrides.setdefault('XCODE_SELECT', str(fake / 'xcode-select'))
        exports = ''.join('export %s=%s; ' % (key, shlex.quote(value)) for key, value in overrides.items())
        return subprocess.run(['/bin/bash', '-c', 'source "$1"; %smain' % exports, '_', str(launcher)],
                              cwd='/', stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=240,
                              env=env)


class LauncherTest(LauncherCase):
    """不联网、几十秒跑完的用例。"""

    def test_runs_desktop_with_the_project_env(self):
        """环境完好：用 .venv_mac 里的 Python、在项目目录里启动 desktop.py，并且不重建环境。"""
        venv = self.sb.clone_good_env()
        (venv / 'keep-me').write_text('环境没被重建的凭据', encoding='utf-8')
        launcher = self.sb.install_launcher()
        proc = self.sb.run(launcher)
        output = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, output)
        result = self.sb.result()
        self.assertIsNotNone(result, output)
        self.assertEqual(result['executable'], str(self.sb.venv_python()))
        self.assertEqual(result['cwd'], str(self.sb.station))
        self.assertTrue((venv / 'keep-me').exists(), '环境完好却被重建了')

    def test_passes_arguments_to_desktop(self):
        """命令行带的参数（如 --demo、带空格的值）原样交给 desktop.py。"""
        self.sb.clone_good_env()
        launcher = self.sb.install_launcher()
        proc = self.sb.run(launcher, '--demo', 'a b')
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.sb.result()['argv'], ['--demo', 'a b'])

    def test_reports_desktop_failure(self):
        """desktop.py 异常退出：启动器同样非零退出，并留下说明，不悄悄结束。"""
        self.sb.clone_good_env()
        launcher = self.sb.install_launcher()
        proc = self.sb.run(launcher, env={'STUB_EXIT': '3'})
        self.assertEqual(proc.returncode, 3)
        self.assertNotEqual(proc.stdout.strip(), '', '没有留下任何说明')

    def test_refuses_when_desktop_is_not_next_to_it(self):
        """放错了位置（旁边没有 desktop.py）：说明该放到哪，非零退出，也不在原地建环境。"""
        launcher = self.sb.install_launcher()
        wrong = self.sb.root / '下载'
        wrong.mkdir()
        launcher = Path(shutil.move(str(launcher), wrong / LAUNCHER.name))
        proc = self.sb.run(launcher)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('butterfly_station', proc.stdout + proc.stderr)
        self.assertFalse((wrong / '.venv_mac').exists())
        self.assertIsNone(self.sb.result())

    def test_finds_station_folder_next_to_it(self):
        """和 butterfly_station 并排放着（比如放在项目根目录）也能找到，环境仍建在 butterfly_station 里。"""
        self.sb.clone_good_env()
        launcher = self.sb.install_launcher(beside=True)
        proc = self.sb.run(launcher)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        result = self.sb.result()
        self.assertEqual(result['executable'], str(self.sb.venv_python()))
        self.assertEqual(result['cwd'], str(self.sb.station))
        self.assertFalse((launcher.parent / '.venv_mac').exists())

    def test_rebuilds_env_whose_python_is_missing(self):
        """拷过来的 .venv_mac 指向不存在的 Python：重建环境，而不是直接报错退出。"""
        self.require_system_python()
        bin_dir = self.sb.station / '.venv_mac' / 'bin'
        bin_dir.mkdir(parents=True)
        os.symlink('/nonexistent/python3', bin_dir / 'python')
        self.assert_rebuilds()

    def test_rebuilds_env_without_the_gui_library(self):
        """环境在但没装界面库（装了一半）：清掉重建，不拿它去启动。"""
        self.require_system_python()
        venv = self.sb.station / '.venv_mac'
        subprocess.run([SYSTEM_PY, '-m', 'venv', str(venv)], check=True, capture_output=True)
        (venv / 'keep-me').write_text('装了一半的环境', encoding='utf-8')
        self.assert_rebuilds()

    def test_missing_python_asks_for_apple_tools_first(self):
        """这台 Mac 没有 Python：先说明再请求系统装开发者工具；不去运行会突然弹窗的系统占位程序。"""
        fake = self.make_fake_bin(tools_installed=False, python_exit=1)
        proc = self.source_and_run(fake, SYS_PY=str(fake / 'python3'), CLT_PY='/nonexistent/python3')
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotEqual(proc.stdout.strip(), '', '没有说明该怎么办')
        self.assertIn('--install', calls(fake / 'xcode-select.log'), '没有请求系统安装开发者工具')
        self.assertFalse((fake / 'python3.log').exists(), '运行了系统 python3 占位程序（真机上会直接弹安装窗）')
        self.assertIsNone(self.sb.result())
        self.assertFalse((self.sb.station / '.venv_mac').exists())

    def test_uses_python3_from_path_when_apple_tools_are_missing(self):
        """没装开发者工具、但 PATH 里有别的可用 Python（比如 python.org 装的）：直接用它。"""
        fake = self.make_fake_bin(tools_installed=False, python_exit=0)
        self.source_and_run(fake, SYS_PY=str(fake / 'system-python3'), CLT_PY='/nonexistent/python3')
        self.assertIn('-m venv --clear', calls(fake / 'python3.log'))
        self.assertNotIn('--install', calls(fake / 'xcode-select.log'), '已经有可用的 Python 却还要求装开发者工具')

    def test_falls_back_to_the_installed_tools_dir(self):
        """开发者工具装了但系统 python3 入口坏了（xcode-select 配置丢失）：改用开发者工具目录里的 python3。"""
        fake = self.make_fake_bin(tools_installed=True, python_exit=1)
        self.source_and_run(fake, SYS_PY=str(fake / 'python3'), CLT_PY=str(fake / 'clt-python3'))
        self.assertIn('-m venv --clear', calls(fake / 'clt-python3.log'))


@unittest.skipUnless(NET, '要联网下载依赖、启动真实界面；用 STATION_LAUNCHER_NET=1 运行')
class LauncherOnlineTest(LauncherCase):
    """贴近“队友拿到项目的第一次双击”的端到端用例。"""

    def test_first_run_builds_env_then_launches(self):
        """全新 Mac 上的第一次双击：从零装好环境（界面库 + 串口库），再启动工作台。"""
        launcher = self.sb.install_launcher()
        proc = self.sb.run(launcher, timeout=900, double_click=True)
        output = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, output)
        result = self.sb.result()
        self.assertIsNotNone(result, output)
        self.assertEqual(result['executable'], str(self.sb.venv_python()))
        probe = subprocess.run([str(self.sb.venv_python()), '-c',
                                'import PySide6.QtWidgets, serial; print(PySide6.__version__, serial.VERSION)'],
                               capture_output=True, text=True)
        self.assertEqual(probe.returncode, 0, probe.stderr)
        self.assertEqual(len(probe.stdout.split()), 2, probe.stdout)  # 界面库、串口库各报出一个版本号

    def test_falls_back_to_the_default_source_when_the_mirror_is_down(self):
        """清华镜像连不上：自动改用 pip 默认的源重试，不因此失败。"""
        proc = self.source_and_run(PIP_INDEX='http://127.0.0.1:9/simple')
        output = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, output)
        self.assertIsNotNone(self.sb.result(), output)

    def test_real_workbench_starts_and_stays_up(self):
        """真实的工作台界面经启动器启动后持续运行，不会一打开就崩溃。"""
        self.sb.clone_good_env()
        shutil.copytree(HERE, self.sb.station, dirs_exist_ok=True, ignore=shutil.ignore_patterns(
            '.venv_mac', '.vendor', '__pycache__', 'artifacts', 'build_gateway', 'deployments', '*.zip', '*.jsonl'))
        launcher = self.sb.install_launcher()
        proc = subprocess.Popen([str(launcher)], cwd='/', stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, start_new_session=True,
                                env=dict(double_click_env(), QT_QPA_PLATFORM='offscreen'))
        try:
            early_exit = proc.wait(timeout=12)
        except subprocess.TimeoutExpired:
            early_exit = None
        finally:
            if early_exit is None:
                os.killpg(proc.pid, signal.SIGTERM)
            out, err = proc.communicate(timeout=30)
        self.assertIsNone(early_exit, '工作台启动后自己退出了：\n%s%s' % (out, err))
        self.assertNotIn('Traceback', err, err)


if __name__ == '__main__':
    unittest.main()
