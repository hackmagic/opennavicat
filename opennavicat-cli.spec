# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec for OpenNavicat CLI (no Qt).
Version info is generated from open_navicat/__init__.py metadata.
"""
# pylint: skip-file

from pathlib import Path

# ── Version info generated from open_navicat/__init__.py ──────────────────────
import open_navicat
# Prerelease suffixes (0.14.1-dev.20261230) are not valid Windows version
# components; the binary version uses the numeric release part only.
_VER_PARTS = [int(x) for x in open_navicat.__version__.split("-", 1)[0].split(".")]
VER = tuple((_VER_PARTS + [0, 0, 0])[:3])
VER_STR = ".".join(str(x) for x in VER)
_VERSION_INFO = f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=({VER[0]}, {VER[1]}, {VER[2]}, 0),
    prodvers=({VER[0]}, {VER[1]}, {VER[2]}, 0),
    mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([
      StringTable('040904B0', [
        StringStruct(u'CompanyName', u'{open_navicat.__org_name__}'),
        StringStruct(u'FileDescription', u'{open_navicat.__app_name__} CLI - {open_navicat.__description__}'),
        StringStruct(u'FileVersion', u'{VER_STR}.0'),
        StringStruct(u'InternalName', u'opennavicat-cli'),
        StringStruct(u'LegalCopyright', u'{open_navicat.__copyright__}'),
        StringStruct(u'OriginalFilename', u'opennavicat-cli.exe'),
        StringStruct(u'ProductName', u'{open_navicat.__app_name__} CLI'),
        StringStruct(u'ProductVersion', u'{VER_STR}.0')])]),
    VarFileInfo([VarStruct(u'Translation', [1033, 1200])])])
"""
with open("version_info_cli.txt", "w", encoding="utf-8") as f:
    f.write(_VERSION_INFO)

block_cipher = None
src = Path(SPECPATH) / "open_navicat"

a = Analysis(
    [str(src / "cli_main.py")],
    pathex=[SPECPATH],
    binaries=[],
    datas=[
        (str(src / "i18n"), "open_navicat/i18n"),
    ],
    hiddenimports=[
        "open_navicat",
        "open_navicat.cli", "open_navicat.cli.app",
        "open_navicat.dal", "open_navicat.dal.base_connector",
        "open_navicat.dal.connection_pool", "open_navicat.dal.local_config",
        "open_navicat.dal.ssh_tunnel",
        # The connectors live in open_navicat.drivers; the dal.* modules above
        # are compatibility shims.  They are imported lazily through the
        # registry (get_connector_class), so PyInstaller cannot discover them by
        # static analysis — every engine must be listed here by hand.
        "open_navicat.drivers", "open_navicat.drivers.registry",
        "open_navicat.drivers.base_connector",
        "open_navicat.drivers.mysql_connector",
        "open_navicat.drivers.postgresql_connector",
        "open_navicat.drivers.sqlite_connector",
        "open_navicat.drivers.duckdb_connector",
        "open_navicat.drivers.mongo_connector",
        "open_navicat.drivers.redis_connector",
        "open_navicat.drivers.sqlserver_connector",
        "open_navicat.drivers.clickhouse_connector",
        "open_navicat.drivers.oracle_connector",
        "open_navicat.models", "open_navicat.services",
        "open_navicat.config", "open_navicat.utils",
        # `mcp serve` imports the SDK lazily inside the command, so PyInstaller
        # cannot see it.  Both the package and the adapter module are named here
        # so a binary built with the [mcp] extra actually serves.
        "open_navicat.mcp", "open_navicat.mcp.server", "open_navicat.mcp.tools",
        "open_navicat.mcp.runner", "open_navicat.mcp.safety",
        # The third-party driver packages.  They are imported inside connector
        # functions, so name them explicitly or the shipped binary is missing
        # the engine the user expects to work.
        "aiomysql", "asyncpg", "aiosqlite", "duckdb", "motor", "redis",
        "pyodbc", "clickhouse_connect", "oracledb",
    ],
    excludes=[
        "PySide6", "PySide6.QtCore", "PySide6.QtGui", "PySide6.QtWidgets",
        "PySide6.QtSvg", "PySide6.QtPrintSupport", "PySide6.QtSvgWidgets",
        "shiboken6", "matplotlib", "numpy", "pandas",
        # Development-only packages.  The release build reuses the virtualenv the
        # tests ran in, so they are importable, but nothing in the CLI imports
        # them at runtime.  Leaving them in adds a few hundred modules for no
        # benefit — mypy alone ships its own type stubs and checker.
        "mypy", "mypy_extensions", "setuptools", "pkg_resources", "_pytest",
        "pytest", "py", "pluggy", "iniconfig",
    ],
    # hooks/ overrides PyInstaller's bundled hook-pyodbc.py, which imports the
    # extension at build time to discover its dependencies.  That import needs a
    # working unixODBC and fails on the macOS build runner.
    hookspath=[str(Path(SPECPATH) / "hooks")], hooksconfig={}, runtime_hooks=[],
    win_no_prefer_redirects=False, win_private_assemblies=False,
    cipher=block_cipher, noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz, a.scripts, a.binaries, a.zipfiles, a.datas, [],
    name="opennavicat-cli",
    version="version_info_cli.txt",
    debug=False, bootloader_ignore_signals=False,
    strip=False, upx=True, upx_exclude=[],
    runtime_tmpdir=None, console=True,
    disable_windowed_traceback=False, argv_emulation=False,
    target_arch=None, codesign_identity=None, entitlements_file=None,
)
