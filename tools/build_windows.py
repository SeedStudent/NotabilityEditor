"""Build a Windows x64 standalone executable without installing the application."""
import argparse
import json
import os
from pathlib import Path
import platform
import subprocess
import sys


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=root / 'dist')
    parser.add_argument('--work', type=Path, default=root / '.pyinstaller-build')
    args = parser.parse_args()
    if sys.platform != 'win32' or platform.machine().lower() not in ('amd64', 'x86_64'):
        raise SystemExit('Build on Windows x64.')
    if sys.version_info[:2] != (3, 11):
        raise SystemExit('Use the project Python 3.11 environment.')
    version = json.loads((root / 'VERSION_INFO.json').read_text('utf-8-sig'))['version']
    env = os.environ.copy()
    onnx_capi = Path(sys.prefix) / 'Lib' / 'site-packages' / 'onnxruntime' / 'capi'
    clean_path = [str(Path(sys.executable).parent), sys.base_prefix]
    if onnx_capi.is_dir():
        clean_path.append(str(onnx_capi))
    clean_path.extend([str(Path(os.environ['SystemRoot']) / 'System32'),
                       os.environ['SystemRoot']])
    env['PATH'] = os.pathsep.join(clean_path)
    for key in ('PYTHONHOME', 'PYTHONPATH', 'QT_PLUGIN_PATH', 'QT_QPA_PLATFORM_PLUGIN_PATH'):
        env.pop(key, None)
    env.update(PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
    command = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--onefile',
               '--windowed', '--noupx', '--name', 'NotabilityEditor-' + version,
               '--icon', str(root / 'assets/notability-viewer.ico'),
               '--version-file', str(root / 'windows_version_info.ver'),
               '--add-data', str(root / 'assets') + ';assets',
               '--runtime-hook', str(root / 'runtime/ne_runtime_qt.py'),
               '--distpath', str(args.output.resolve()), '--workpath', str(args.work.resolve() / 'build'),
               '--specpath', str(args.work.resolve()), str(root / 'main.py')]
    subprocess.run(command, cwd=root, env=env, check=True)


if __name__ == '__main__':
    main()
