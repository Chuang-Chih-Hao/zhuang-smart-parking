"""單向回報實體車位、車道與閘門。網站無法透過此程式開閘。"""
import argparse, json, os, secrets, sys, threading, time
from pathlib import Path
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT/'莊停車場_USB整合版/ZhuangUSB'))
from windows import parking_usb as pc
REMOTE = 'https://zhuang-smart-parking.onrender.com'
LOCAL = 'http://127.0.0.1:5088'

class Direct(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def snapshot(status, boot, seq):
    state, _, _, free, slots, a, b, passed = status
    if (len(slots)!=4 or any(v not in ('0','1') for v in (*slots,a,b,passed))
            or str(slots.count('0'))!=free or state not in pc.STATES):
        raise ValueError('無效的感測器狀態')
    sensors = {f'P{i}':v=='1' for i,v in enumerate(slots,1)}
    sensors.update(A=a=='1',B=b=='1')
    gate = {'OPEN':'OPEN','HOLD':'OPEN','CLOSING':'CLOSING','INIT':'UNKNOWN'}.get(state,'CLOSED')
    return dict(boot_id=boot,sequence=seq,sensors=sensors,gate=gate)

def post(base, key, data):
    request = Request(base+'/api/device/state',json.dumps(data).encode(),
                      {'Content-Type':'application/json','Authorization':'Bearer '+key})
    with build_opener(Direct).open(request,timeout=5) as r:
        if json.load(r).get('accepted') is not True:
            raise ValueError('網站拒收狀態')

def local_site():
    sys.path.insert(0,str(ROOT))
    os.environ.update(DATABASE_URL='sqlite:///'+(ROOT/'instance/usb-local.db').as_posix(),
                      DEVICE_TOKEN=secrets.token_hex(32),SEED_DEMO='false',APP_ENV='development',
                      ADMIN_PASSWORD='',CAMERA_TOKEN='')
    from app import app
    from werkzeug.serving import make_server
    ctl = app.extensions['parking_controller']
    ctl.mode('HARDWARE')
    server=make_server('127.0.0.1',5088,app)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    print(LOCAL+'/display',flush=True)
    return app.config['DEVICE_TOKEN']

class Reporter(pc.Link):
    def __init__(self, port, base, key):
        super().__init__(port)
        self.base,self.key=base,key
        self.latest=None
        self.finished=threading.Event()
        self.ready=threading.Event()
        self.failed=None
        threading.Thread(target=self.upload,daemon=True).start()

    def poll(self):
        super().poll()
        if self.online():
            self.latest=(self.last,self.status)

    def upload(self):
        boot=secrets.token_hex(12)
        seq=0
        previous=None
        sent=0
        retry=0
        while not self.finished.wait(.08):
            now=time.monotonic()
            sample=self.latest
            if not sample or now-sample[0]>=1.6 or now<retry:
                continue
            state=sample[1]
            if previous==state and now-sent<3:
                continue
            seq+=1
            try:
                data=snapshot(state,boot,seq)
                post(self.base,self.key,data)
                if previous!=state or self.failed:
                    print('網站已接收',data['sensors'],data['gate'],flush=True)
                self.failed=None
                previous,sent=state,now
                self.ready.set()
            except (OSError,ValueError) as exc:
                reason=exc.code if isinstance(exc,HTTPError) else type(exc).__name__
                if reason!=self.failed:
                    print('網站同步失敗',reason,'請檢查裝置憑證、網路與實體模式',flush=True)
                self.failed=reason
                retry=time.monotonic()+5

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--port',required=True)
    parser.add_argument('--render',action='store_true')
    parser.add_argument('--supervised',action='store_true',help='車道清空且有人看管時從 RAM 啟動')
    parser.add_argument('--camera',action='store_true',help='啟動原本的即時攝影機與自動辨識')
    parser.add_argument('--seconds',type=int,default=0)
    args=parser.parse_args()
    if args.render:
        from device_setup import token
        key=token()
    else:
        key=local_site()
    def run(port):
        link=Reporter(port,REMOTE if args.render else LOCAL,key)
        try:
            if args.camera:
                return pc.run(port,True,link)
            start=time.monotonic()
            warned=False
            while True:
                link.poll()
                if not link.online() and (link.status or time.monotonic()-start>8):
                    raise SystemExit('ESP32 無有效狀態，停止回報')
                if args.seconds and time.monotonic()-start>=args.seconds:
                    if link.online() and link.status[0]=='CLOSED' and link.status[5:7]==('0','0'):
                        break
                    if not warned:
                        print('計時結束，等待車道清空且 CLOSED，繼續監看，不發關閘命令。',flush=True)
                        warned=True
                time.sleep(.02)
            if not link.ready.is_set() or link.failed:
                raise SystemExit('尚未完成網站同步')
        finally:
            link.finished.set()
    if args.supervised:
        from start_board import start
        start(args.port,run)
    else:
        with pc.open_port(args.port) as port:
            run(port)

if __name__=='__main__':
    try:
        main()
    except KeyboardInterrupt:
        pass
