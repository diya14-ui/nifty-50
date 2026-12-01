# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_submodules

hiddenimports = ['sklearn.linear_model']
hiddenimports += collect_submodules('yfinance')


a = Analysis(
    ['../src/valuation_app.py'],
    pathex=[],
    binaries=[],
    datas=[('C:/Users/diyaj/OneDrive/Desktop/ml/data/processed/nifty50_companies_verified.csv', 'data/processed'), ('C:/Users/diyaj/OneDrive/Desktop/ml/data/processed/market/live_market_data.csv', 'data/processed/market'), ('C:/Users/diyaj/OneDrive/Desktop/ml/data/processed/ml/labeled_data.csv', 'data/processed/ml'), ('C:/Users/diyaj/OneDrive/Desktop/ml/models/logistic_regression.joblib', 'models'), ('C:/Users/diyaj/OneDrive/Desktop/ml/models/label_encoder.joblib', 'models')],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='NIFTY50_Valuation_Checker',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
