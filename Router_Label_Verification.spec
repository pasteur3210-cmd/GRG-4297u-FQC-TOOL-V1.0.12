from PyInstaller.utils.hooks import collect_all
hiddenimports=[]; datas=[('config', 'config'), ]; binaries=[('tools/Fping.exe','tools')]
for pkg in ['ttkbootstrap','zxingcpp','cv2']:
    d,b,h=collect_all(pkg); datas+=d; binaries+=b; hiddenimports+=h
a=Analysis(['main.py'],pathex=[],binaries=binaries,datas=datas+[('HD.ico','.')],hiddenimports=hiddenimports)
pyz=PYZ(a.pure)
exe=EXE(pyz,a.scripts,a.binaries,a.datas,[],name='Router Label Verification Tool V1.0.12',debug=False,bootloader_ignore_signals=False,strip=False,upx=False,console=False,icon='HD.ico')
