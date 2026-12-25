"""離線 OCR 及有人看管的 ESP32 RAM 測試。絕不寫入開機檔。"""
import sys, time, tempfile
from pathlib import Path
import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
USB = ROOT / "莊停車場_USB整合版/ZhuangUSB"
sys.path.insert(0, str(USB))
from windows import parking_usb as pc

def read(path):
    return cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)

def pictures():
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        other = next(p.name for p in ROOT.glob('車牌辨識_*') if (p/'AZR-6072.png').exists())
        for group, accept in [('車牌辨識_白名單', True), (other, False)]:
            images = sorted((ROOT/group).glob('*.png'))
            assert len(images) == 5
            for path in images:
                d = pc.save_capture(read(path), folder/path.stem)
                print(path.name, d, flush=True)
                assert d and pc.display_plate(d['plate']) == path.stem
                assert pc.allowed(d['plate']) == accept
                assert len(list((folder/path.stem).glob('*.jpg'))) == 3
        assert pc.save_capture(np.full((480,640,3),255,np.uint8), folder) is None
        assert len(list(folder.glob('*.jpg'))) == 2
        print('OCR PASS')

# 僅在記憶體附加測試刺激。真實感測器仍保有效力，任一真實車道訊號會中止模擬。
STIM = """
            if a or b:
                testing = False
            if testing:
                if line in ('TEST ENTRY','TEST EXIT','TEST CLEAR','TEST FULL','TEST BOTH'):
                    stimulus = line.split()[1]
                    line = ''
                a = stimulus in ('ENTRY','BOTH','FULL')
                b = stimulus in ('EXIT','BOTH')
                if stimulus == 'FULL':
                    occupied = (True,)*4
"""

def bench(name):
    from mpremote.transport_serial import SerialTransport
    source = (USB/'esp32/main.py').read_text(encoding='utf8')
    marker = '            reply = gate.update'
    assert source.count(marker) == 1
    source = source.replace('    rx = Receiver()', "    testing, stimulus = True, 'CLEAR'\n    rx = Receiver()")
    source = source.replace(marker, STIM + marker)
    source = source.replace('servo.duty_ns(us * 1000)', '(servo.duty_ns(us * 1000), time.sleep_ms(35), print("PWM_NS",servo.duty_ns()))')
    dev = SerialTransport(name)
    p = dev.serial
    try:
        dev.enter_raw_repl(soft_reset=False)
        dev.exec("from machine import Pin\nassert all(Pin(i,Pin.IN).value() for i in (27,14,32,33,25,26))")
        dev.exec_raw_no_follow(source)
        p.timeout = 0
        raw_read = p.read
        def trace(size):
            chunk = raw_read(size)
            if chunk and (b'PWM' in chunk or b'#ZP1' not in chunk):
                print(chunk, flush=True)
            return chunk
        p.read = trace
        link = pc.Link(p)
        def wait(state, stimulus=None, seconds=6):
            if stimulus:
                p.write(('TEST '+stimulus+'\r\n').encode())
            end = time.monotonic()+seconds
            while time.monotonic() < end:
                link.poll()
                if link.online() and link.status[0] == state:
                    return link.ticket()
                time.sleep(.015)
            raise RuntimeError((state, link.status, link.buffer))
        wait('CLOSED')
        wait('FULL','FULL')
        wait('CLOSED','CLEAR')
        wait('CONFLICT','BOTH')
        wait('CLOSED','CLEAR')
        ticket = wait('WAIT','ENTRY')
        bad = pc.recognize_plate(read(next(ROOT.glob('車牌辨識_*/AZR-6072.png'))))
        if not bad or link.authorize(ticket,bad['plate'])[0]:
            raise RuntimeError('拒絕測試異常')
        wait('CLOSED','CLEAR')
        ticket = wait('WAIT','ENTRY')
        photo = ROOT/'車牌辨識_白名單/AMH-8306.png'
        d = pc.recognize_plate(read(photo))
        print('入口照片',d)
        if not d or d['plate'] != 'AMH8306' or not link.authorize(ticket,d['plate'])[0]:
            raise RuntimeError('未獲授權')
        wait('OPEN')
        for direction, other in [('IN','EXIT'),('OUT','ENTRY')]:
            if direction == 'OUT':
                wait('OPEN','EXIT')
            assert link.status[1] == direction
            p.write(('TEST '+other+'\r\n').encode())
            time.sleep(.45)
            link.poll()
            assert link.status[-1] == '1'
            start = time.monotonic()
            wait('CLOSING','CLEAR')
            assert time.monotonic()-start >= 2
            wait('CLOSED')
        print('USB PASS')
    finally:
        p.write(b'\x03')
        time.sleep(.3)
        dev.exit_raw_repl()
        p.close()

if __name__ == '__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--supervised':
        bench(sys.argv[2])
    else:
        pictures()
