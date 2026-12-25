"""在空閒的 MicroPython REPL 啟動正式 USB 程式，只載入 RAM。"""
import sys, time
from mpremote.transport_serial import SerialTransport
from parking_bridge import ROOT, pc

def start(name, connected=None, managed=False, test_source=None):
    source=(ROOT/'莊停車場_USB整合版/ZhuangUSB/esp32/main.py').read_bytes()
    if test_source is not None:
        source=test_source
    if managed:
        source=b'USB_MANAGED=True\n'+source
    with pc.open_port(name) as port:
        port.timeout=1
        data=port.read(512)
        if b'#ZP1 STATE' in data:
            if managed:
                raise SystemExit('已有程式執行。確認車道清空及關閘後重設，再啟動雙向版。')
            print('USB 已在執行')
            if connected:
                port.timeout=0
                connected(port)
            return
        if data.strip():
            raise SystemExit('埠已有資料，請先確認板端狀態')
        port.write(b'\r')
        if b'>>>' not in port.read(128):
            raise SystemExit('沒有 MicroPython 提示符，未中斷板端程式')
    dev=SerialTransport(name)
    try:
        dev.enter_raw_repl(soft_reset=False)
        dev.exec("from machine import Pin\nimport time\nfor _ in range(12):\n if not (Pin(27,Pin.IN).value() and Pin(14,Pin.IN).value()): raise ValueError('lane occupied')\n time.sleep_ms(50)")
        dev.exec_raw_no_follow(source)
        dev.serial.timeout=0
        link=pc.Link(dev.serial)
        end=time.monotonic()+6
        while time.monotonic()<end:
            link.poll()
            if link.online() and link.status[0]=='CLOSED':
                print('正式 USB 程式已待命，重設後需重新載入')
                if connected:
                    connected(dev.serial)
                return
            time.sleep(.03)
        raise SystemExit('未確認待命，請檢查車道與板端')
    finally:
        dev.serial.close()

if __name__=='__main__':
    if len(sys.argv)!=3 or sys.argv[1]!='--supervised':
        raise SystemExit('請先確認有人看管且閘桿周圍已清空，再指定 --supervised COM5')
    start(sys.argv[2])
