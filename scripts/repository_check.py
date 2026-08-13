from pathlib import Path
FORBIDDEN={'__pycache__','.pytest_cache','.mypy_cache','.ruff_cache','build','dist','release','logs','runs','output'}
root=Path(__file__).resolve().parents[1]; bad=[]
for p in root.rglob('*'):
 rel=p.relative_to(root)
 if any(x in FORBIDDEN for x in rel.parts) or any(':' in x or '\\' in x for x in rel.parts) or (p.is_file() and p.suffix.lower() in {'.pyc','.pyo'}): bad.append(str(rel))
if bad:
 print('Repository check: FAIL'); [print(' - '+x) for x in sorted(set(bad))]; raise SystemExit(1)
print('Repository check: PASS')
