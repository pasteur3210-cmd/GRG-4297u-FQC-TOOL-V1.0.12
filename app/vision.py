import cv2
import pytesseract
from PIL import Image
from .ocr_runtime import OCRRuntimeStatus
try:
    import zxingcpp
except ImportError:
    zxingcpp = None

def decode_barcodes(frame):
    if zxingcpp is None: return []
    rgb=cv2.cvtColor(frame,cv2.COLOR_BGR2RGB)
    return [x.text for x in zxingcpp.read_barcodes(rgb) if x.text]

def ocr_frame(frame, runtime: OCRRuntimeStatus):
    if not runtime.available:
        searched='\n'.join(f'- {p}' for p in runtime.searched_paths)
        raise RuntimeError('找不到 Tesseract OCR 執行環境。\n\n已搜尋：\n'+(searched or '- 無可用搜尋路徑'))
    rgb=cv2.cvtColor(frame,cv2.COLOR_BGR2RGB)
    return pytesseract.image_to_string(Image.fromarray(rgb),lang='eng',config='--psm 6')
