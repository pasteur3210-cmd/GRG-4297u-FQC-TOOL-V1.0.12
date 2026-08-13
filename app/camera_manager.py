import cv2

class CameraManager:
    def __init__(self):
        self.cap = None; self.index = 0; self.backend_name = ""
    def scan(self, max_index=9):
        found=[]
        for idx in range(max_index+1):
            cap=cv2.VideoCapture(idx, cv2.CAP_DSHOW)
            if cap.isOpened():
                ok,_=cap.read()
                if ok: found.append(idx)
            cap.release()
        return found
    def open(self,index):
        self.close(); self.index=index
        for name,backend in [("DirectShow",cv2.CAP_DSHOW),("MediaFoundation",cv2.CAP_MSMF),("Default",cv2.CAP_ANY)]:
            cap=cv2.VideoCapture(index,backend)
            if cap.isOpened():
                self.cap=cap; self.backend_name=name
                self.cap.set(cv2.CAP_PROP_FRAME_WIDTH,1280); self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT,720)
                return True
            cap.release()
        return False
    def read(self):
        return self.cap.read() if self.cap and self.cap.isOpened() else (False,None)
    def autofocus(self):
        if not self.cap: return False,0.0
        ok=bool(self.cap.set(cv2.CAP_PROP_AUTOFOCUS,1)); value=float(self.cap.get(cv2.CAP_PROP_AUTOFOCUS)); return ok,value
    def close(self):
        if self.cap: self.cap.release()
        self.cap=None
