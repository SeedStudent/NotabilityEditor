"""Run via tools/build_macos.py on a native Apple Silicon macOS host."""
import json
import os
from pathlib import Path

root = Path(SPECPATH).resolve().parents[1]
metadata = json.loads((root / 'VERSION_INFO.json').read_text(encoding='utf8'))
icon = Path(os.environ['NE_MACOS_ICON'])
signing_identity = os.environ.get('MACOS_SIGNING_IDENTITY') or None
data = [(str(root / 'assets'), 'assets')]
for filename in ('LICENSE', 'LICENSE_SCOPE', 'THIRD_PARTY_NOTICES', 'DISCLAIMER', 'VERSION_INFO.json'):
    data.append((str(root / filename), '.'))
a = Analysis(
    [str(root / 'main.py')],
    pathex=[str(root)],
    binaries=[],
    datas=data,
    hiddenimports=['PyQt6.QtPdf', 'PyQt6.QtSvg', 'PyQt6.QtOpenGL', 'PyQt6.QtOpenGLWidgets'],
    hookspath=[],
    runtime_hooks=[str(root / 'runtime' / 'ne_runtime_qt.py')],
    excludes=['tkinter', 'PyQt5', 'PySide2', 'PySide6'],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True,
    name='NotabilityEditor', debug=False, bootloader_ignore_signals=False,
    strip=False, upx=False, console=False, argv_emulation=False,
    target_arch='arm64', codesign_identity=signing_identity, entitlements_file=None,
)
collection = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='NotabilityEditor')
document_types = []
imported_types = []
for extension, role, name in (('ntb', 'Editor', 'Notability Bundle'), ('note', 'Viewer', 'Notability Note')):
    identifier = 'io.github.seedstudent.notabilityeditor.' + extension
    document_types.append({
        'CFBundleTypeName': name, 'CFBundleTypeRole': role,
        'CFBundleTypeExtensions': [extension], 'LSHandlerRank': 'Alternate',
        'CFBundleTypeIconFile': icon.name, 'LSItemContentTypes': [identifier],
    })
    imported_types.append({
        'UTTypeIdentifier': identifier, 'UTTypeDescription': name,
        'UTTypeConformsTo': ['public.data'],
        'UTTypeTagSpecification': {'public.filename-extension': [extension]},
    })
app = BUNDLE(
    collection,
    name='NotabilityEditor.app', icon=str(icon),
    bundle_identifier='io.github.SeedStudent.NotabilityEditor',
    version=metadata['base_version'],
    info_plist={
        'CFBundleDisplayName': 'NotabilityEditor',
        'CFBundleShortVersionString': metadata['base_version'],
        'CFBundleVersion': '8015',
        'NEReleaseVersion': metadata['version'],
        'LSMinimumSystemVersion': '14.0',
        'LSApplicationCategoryType': 'public.app-category.education',
        'NSHighResolutionCapable': True,
        'NSRequiresAquaSystemAppearance': True,
        'CFBundleDocumentTypes': document_types,
        'UTImportedTypeDeclarations': imported_types,
        'NSHumanReadableCopyright': 'Original project contributions: 0BSD. Third-party licenses apply.',
    },
)
