from pathlib import Path
root=Path(__file__).resolve().parents[1]
if root.name!='01_GITHUB_UPLOAD': print('Source package check: FAIL'); raise SystemExit(1)
for p in root.rglob('*'):
 rel=p.relative_to(root)
 if any(':' in x or '\\' in x for x in rel.parts): print('Source package check: FAIL - '+str(rel)); raise SystemExit(1)
print('Source package check: PASS')
