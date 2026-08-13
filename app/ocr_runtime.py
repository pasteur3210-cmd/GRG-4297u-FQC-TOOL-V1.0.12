from __future__ import annotations
import os, shutil, subprocess, sys, tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable
import pytesseract

@dataclass
class OCRRuntimeStatus:
    available: bool
    tesseract_path: Path | None = None
    tessdata_path: Path | None = None
    temp_path: Path | None = None
    version: str = ""
    searched_paths: list[str] = field(default_factory=list)
    reason: str = ""

def application_dir() -> Path:
    return Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]

def _ascii_runtime_root() -> Path:
    if os.name == 'nt':
        base = Path(os.environ.get('PROGRAMDATA', r'C:\ProgramData')) / 'RouterLabelTool'
    else:
        # Never create a literal Windows path inside the source tree during Linux/GitHub tests.
        base = Path(tempfile.gettempdir()) / 'RouterLabelTool'
    (base / "Temp").mkdir(parents=True, exist_ok=True)
    (base / "Runtime").mkdir(parents=True, exist_ok=True)
    return base

def _is_ascii_path(path: Path) -> bool:
    try: str(path).encode("ascii"); return True
    except UnicodeEncodeError: return False

def _candidate_paths(extra_paths: Iterable[str | Path] | None = None) -> list[Path]:
    candidates=[]
    if extra_paths: candidates.extend(Path(p).expanduser() for p in extra_paths if str(p).strip())
    app=application_dir()
    candidates += [app/'Tesseract-OCR'/'tesseract.exe', app/'tesseract.exe',
        Path(os.environ.get('ProgramFiles',r'C:\Program Files'))/'Tesseract-OCR'/'tesseract.exe',
        Path(os.environ.get('ProgramFiles(x86)',r'C:\Program Files (x86)'))/'Tesseract-OCR'/'tesseract.exe']
    hit=shutil.which('tesseract');
    if hit: candidates.append(Path(hit))
    result=[]; seen=set()
    for p in candidates:
        k=str(p).lower()
        if k not in seen: seen.add(k); result.append(p)
    return result

def _stage_runtime(exe: Path, debug=None) -> Path:
    if _is_ascii_path(exe): return exe
    target_root=_ascii_runtime_root()/'Runtime'/'Tesseract-OCR'
    source_root=exe.parent
    if debug: debug(f"OCR_RUNTIME_STAGE source={source_root} target={target_root}")
    if target_root.exists(): shutil.rmtree(target_root, ignore_errors=True)
    shutil.copytree(source_root, target_root)
    return target_root/'tesseract.exe'

def configure_tesseract(extra_paths=None, debug: Callable[[str],None]|None=None) -> OCRRuntimeStatus:
    searched=[]; runtime_root=_ascii_runtime_root(); temp_path=runtime_root/'Temp'
    os.environ['TEMP']=str(temp_path); os.environ['TMP']=str(temp_path); tempfile.tempdir=str(temp_path)
    for candidate in _candidate_paths(extra_paths):
        searched.append(str(candidate));
        if debug: debug(f"OCR_RUNTIME_SEARCH path={candidate}")
        if not candidate.is_file(): continue
        try: candidate=_stage_runtime(candidate,debug)
        except Exception as exc:
            if debug: debug(f"OCR_RUNTIME_STAGE_FAIL error={exc!r}"); continue
        tessdata=candidate.parent/'tessdata'; eng=tessdata/'eng.traineddata'
        if not eng.is_file():
            if debug: debug(f"OCR_RUNTIME_REJECT missing={eng}"); continue
        try:
            cp=subprocess.run([str(candidate),'--version'],capture_output=True,text=True,timeout=10,check=True,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            version=(cp.stdout or cp.stderr or '').splitlines()[0].strip()
        except Exception as exc:
            if debug: debug(f"OCR_RUNTIME_REJECT version_check_failed={exc!r}"); continue
        pytesseract.pytesseract.tesseract_cmd=str(candidate); os.environ['TESSDATA_PREFIX']=str(tessdata)
        if debug: debug(f"OCR_RUNTIME_READY executable={candidate} tessdata={tessdata} temp={temp_path} version={version}")
        return OCRRuntimeStatus(True,candidate,tessdata,temp_path,version,searched)
    return OCRRuntimeStatus(False,temp_path=temp_path,searched_paths=searched,reason='找不到可用的Tesseract OCR執行環境或eng.traineddata。')
