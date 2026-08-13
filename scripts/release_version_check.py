from __future__ import annotations
import json,re
from pathlib import Path
root=Path(__file__).resolve().parents[1]
def fail(m): print('Release version check: FAIL - '+m); raise SystemExit(1)
version=(root/'VERSION').read_text(encoding='utf-8').strip(); ev='V'+version
m=json.loads((root/'release_manifest.json').read_text(encoding='utf-8'))
if m.get('version')!=version: fail('manifest mismatch')
checks={
'app/gui.py': "APP_VERSION='"+version+"'",
'README.md':ev,
'CHANGELOG.md':ev,
'Router_Label_Verification.spec':'Router Label Verification Tool '+ev,
'.github/workflows/build-windows.yml':'Router_Label_Verification_Tool_'+ev+'_Windows.zip',
'package_release.ps1':'VERSION'}
for f,s in checks.items():
 t=(root/f).read_text(encoding='utf-8')
 if s not in t: fail(f+' missing '+s)
wf=(root/'.github/workflows/build-windows.yml').read_text(encoding='utf-8')
if 'Router_Label_Verification_Tool_'+ev+'_Windows' not in wf: fail('artifact mismatch')
active=['app/gui.py','Router_Label_Verification.spec','.github/workflows/build-windows.yml']
for f in active:
 for x in re.findall(r'V\d+\.\d+\.\d+', (root/f).read_text(encoding='utf-8')):
  if x!=ev: fail(f+' stale '+x)
print('Release version check: PASS'); print('Version='+version)
