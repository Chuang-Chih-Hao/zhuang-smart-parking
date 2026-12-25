"""用既有圖片取代攝影機，走完整自動拍攝流程。"""
import time
import pytest
from verify_usb import ROOT,pc,read

@pytest.mark.parametrize('plate,permit',[('AMH-8306',True),('AZR-6072',False)])
def test_auto(monkeypatch,tmp_path,plate,permit):
    frame=read(next(ROOT.glob('車牌辨識_*/'+plate+'.png')))
    start=time.monotonic()
    ticket='0123456789abcdef1234'
    sent=[]
    calls=[]
    results=[]
    class Camera:
        def isOpened(self): return True
        def read(self): return True,frame
        def release(self): pass
    class Port:
        in_waiting=256
        reply=b''
        def read(self,n):
            reply,self.reply=self.reply,b''
            return reply+f'#ZP1 STATE WAIT - {ticket} 4 0000 1 0 0\r\n'.encode()
        def write(self,data):
            sent.append(data)
            self.reply=data.replace(b'AUTH',b'OK')
            return len(data)
    def key(ms):
        time.sleep(.02)
        if time.monotonic()-start>20 or (results and time.monotonic()-results[0][0]>.45):
            return ord('q')
        return -1
    save=pc.save_capture
    def capture(image):
        calls.append(time.monotonic()-start)
        return save(image,tmp_path)
    monkeypatch.setattr(pc,'save_capture',capture)
    monkeypatch.setattr(pc,'result',lambda p,ok,why:results.append((time.monotonic(),p,ok)))
    monkeypatch.setattr(pc.cv2,'VideoCapture',lambda *args:Camera())
    monkeypatch.setattr(pc.cv2,'imshow',lambda *args:None)
    monkeypatch.setattr(pc.cv2,'destroyAllWindows',lambda:None)
    monkeypatch.setattr(pc.cv2,'waitKey',key)
    pc.run(Port(),True)
    assert len(calls)==1 and calls[0]>=.35
    assert len(results)==1 and results[0][1:]==(plate.replace('-',''),permit)
    assert sent==([f'#ZP1 AUTH {ticket} AMH8306\r\n'.encode()] if permit else [])
    assert len(list(tmp_path.glob('*.jpg')))==3
