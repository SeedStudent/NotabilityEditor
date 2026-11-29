"""Build a native arm64 .app and drag-to-Applications DMG on macOS."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def run(*arguments, **kwargs):
    print('+', ' '.join(str(argument) for argument in arguments), flush=True)
    return subprocess.run([str(argument) for argument in arguments], check=True, **kwargs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'dist-macos')
    args = parser.parse_args()
    if sys.platform != 'darwin' or platform.machine() != 'arm64':
        parser.error('Use a native arm64 Python on an Apple Silicon Mac. Windows and Rosetta builds are not supported.')
    if tuple(int(part) for part in platform.mac_ver()[0].split('.')[:1]) < (14,):
        parser.error('macOS 14 or later is required by the bundled ONNX Runtime.')
    for command in ('iconutil', 'hdiutil', 'codesign', 'lipo', 'ditto'):
        if shutil.which(command) is None:
            parser.error('Missing macOS build tool: ' + command)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    work = output / '.build'
    work.mkdir(exist_ok=True)
    metadata = json.loads((ROOT / 'VERSION_INFO.json').read_text(encoding='utf8'))
    version = metadata['version']
    iconset = work / 'NotabilityEditor.iconset'
    run(sys.executable, ROOT / 'tools' / 'build_macos_icon.py', iconset)
    icon = work / 'NotabilityEditor.icns'
    run('iconutil', '-c', 'icns', '-o', icon, iconset)
    environment = os.environ.copy()
    environment['NE_MACOS_ICON'] = str(icon)
    environment['MACOSX_DEPLOYMENT_TARGET'] = '14.0'
    run(sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean',
        '--distpath', output, '--workpath', work / 'pyinstaller',
        ROOT / 'packaging' / 'macos' / 'NotabilityEditor.spec', env=environment, cwd=ROOT)
    bundle = output / 'NotabilityEditor.app'
    run('codesign', '--verify', '--deep', '--strict', bundle)
    stage = work / 'dmg-root'
    stage.mkdir(exist_ok=True)
    target = stage / bundle.name
    # Build work is task-owned. Remove only the previously staged app.
    if target.exists():
        if target.is_symlink() or not target.resolve().is_relative_to(work.resolve()):
            raise RuntimeError('Unexpected staging path')
        shutil.rmtree(target)
    run('ditto', bundle, target)
    applications = stage / 'Applications'
    if not applications.is_symlink():
        applications.symlink_to('/Applications', target_is_directory=True)
    (stage / '安装说明.txt').write_text(
        f'NotabilityEditor {version}\n\n'
        '适用于 Apple Silicon（M 系列）Mac，macOS 14 或以上。\n'
        '将 NotabilityEditor 拖入 Applications（应用程序），然后从应用程序启动。\n'
        '免费、自制开源软件。NTB 可阅读和编辑，NOTE 以阅读和导出为主。\n'
        '用户数据：~/Library/Application Support/NotabilityEditor\n'
        '源码：https://github.com/SeedStudent/NotabilityEditor\n\n'
        '此构建默认使用本地临时签名，未经 Apple 公证。若系统阻止首次打开，\n'
        '请核实下载来源后，在“系统设置 → 隐私与安全性”中按系统提示处理。\n', encoding='utf8')
    dmg = output / f'NotabilityEditor-{version}-macOS-arm64.dmg'
    run('hdiutil', 'create', '-ov', '-format', 'UDZO', '-fs', 'HFS+',
        '-volname', f'NotabilityEditor {version}', '-srcfolder', stage, dmg)
    run('hdiutil', 'verify', dmg)
    # Verify the bytes actually delivered by the DMG, copied out like an installation.
    mount = work / 'mounted-dmg'
    mount.mkdir(exist_ok=True)
    installed = work / 'installed' / 'NotabilityEditor.app'
    installed.parent.mkdir(exist_ok=True)
    run('hdiutil', 'attach', '-readonly', '-nobrowse', '-mountpoint', mount, dmg)
    try:
        run('ditto', mount / 'NotabilityEditor.app', installed)
    finally:
        run('hdiutil', 'detach', mount)
    run('codesign', '--verify', '--deep', '--strict', installed)
    checksums = output / f'NotabilityEditor-{version}-macOS-arm64-SHA256SUMS.txt'
    checksums.write_text(hashlib.sha256(dmg.read_bytes()).hexdigest() + '  ' + dmg.name + '\n',
                         encoding='utf8')
    print('Created: ' + str(dmg), flush=True)


if __name__ == '__main__':
    main()
