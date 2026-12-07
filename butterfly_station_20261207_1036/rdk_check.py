"""Report which shared libraries the bundled Qt runtime cannot find on this system.

install_rdk.sh runs this after copying the workbench. Every "MISSING" line names one system
library the board lacks (it may then be supplied from the package's deps/ folder); every
"ERROR" line means the bundled runtime itself could not be checked. Exit status 0 when
everything loads.
"""
import ctypes
import os
import re
import sys

# Everything the workbench loads between "import PySide6.QtWidgets" and its first window on X11,
# relative to butterfly_station/.vendor. Load in dependency order: each library pulls in the
# system libraries it needs, so one missing name at a time is reported.
BUNDLED = (
    'shiboken6/libshiboken6.abi3.so.6.8',
    'shiboken6/Shiboken.abi3.so',
    'PySide6/libpyside6.abi3.so.6.8',
    'PySide6/QtCore.abi3.so',
    'PySide6/QtGui.abi3.so',
    'PySide6/QtWidgets.abi3.so',
    'PySide6/Qt/lib/libQt6Core.so.6',
    'PySide6/Qt/lib/libQt6Gui.so.6',
    'PySide6/Qt/lib/libQt6Widgets.so.6',
    'PySide6/Qt/lib/libQt6DBus.so.6',
    'PySide6/Qt/lib/libQt6XcbQpa.so.6',
    'PySide6/Qt/plugins/platforms/libqxcb.so',
    'PySide6/Qt/plugins/xcbglintegrations/libqxcb-glx-integration.so',
    'PySide6/Qt/plugins/xcbglintegrations/libqxcb-egl-integration.so',
    'PySide6/Qt/plugins/platforminputcontexts/libibusplatforminputcontextplugin.so',
)

# How the dynamic loader names a library it could not open, e.g.
# "libxcb-cursor.so.0: cannot open shared object file: No such file or directory"
_LOADER = re.compile(r'(?<![\w./-])([\w.+-]+\.so(?:\.[0-9]+)*): cannot open shared object file')


def missing_sonames(text):
    """The libraries the dynamic loader could not open, as named in an error message."""
    return sorted(set(_LOADER.findall(text)))


def probe(vendor):
    """(missing system libraries, problems with the bundled files themselves)."""
    missing, errors = [], []
    for rel in BUNDLED:
        path = os.path.join(vendor, *rel.split('/'))
        if not os.path.isfile(path):
            errors.append('%s: 安装包里缺少这个文件' % rel)
            continue
        try:
            ctypes.CDLL(path)
        except OSError as exc:
            names = missing_sonames(str(exc))
            if names:
                missing.extend(names)
            else:
                errors.append('%s: %s' % (rel, exc))
    return sorted(set(missing)), errors


def main(argv):
    if len(argv) != 2:
        print(__doc__.strip())
        return 2
    missing, errors = probe(argv[1])
    for name in missing:
        print('MISSING ' + name)
    for text in errors:
        print('ERROR ' + text)
    return 0 if not missing and not errors else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv))
