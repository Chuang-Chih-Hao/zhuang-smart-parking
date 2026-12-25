"""雙向版。單一執行緒持有序列埠，網路和 OCR 各自背景執行。"""
import argparse, json, secrets, sqlite3, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.request import Request, build_opener
import numpy as np
from parking_bridge import ROOT, pc, snapshot, REMOTE, Direct
from start_board import start
from spots import Spots

def exchange(base,key,data):
    req=Request(base+'/api/usb/sync',json.dumps(data).encode(),
                {'Content-Type':'application/json','Authorization':'Bearer '+key})
    with build_opener(Direct).open(req,timeout=4) as r:
        return json.load(r)

def scan(image):
    if image:
        frame=pc.cv2.imdecode(np.fromfile(image,np.uint8),pc.cv2.IMREAD_COLOR)
        d=pc.recognize_plate(frame)
    else:
        cap=pc.cv2.VideoCapture(pc.CAMERA_INDEX,pc.cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap.release()
            cap=pc.cv2.VideoCapture(pc.CAMERA_INDEX)
        try:
            for _ in range(5):
                ok,frame=cap.read()
            if not ok:
                raise OSError('無攝影機影像')
            d=pc.save_capture(frame)
        finally:
            cap.release()
    return d['plate'] if d else ''

class Live(pc.Link):
    def __init__(self,port,image,dbfile,send,camera=None):
        super().__init__(port)
        self.db=sqlite3.connect(dbfile)
        self.db.executescript('CREATE TABLE IF NOT EXISTS journal(k TEXT PRIMARY KEY,data TEXT,sent INT);'
                              'CREATE TABLE IF NOT EXISTS config(k TEXT PRIMARY KEY,data TEXT);')
        row=self.db.execute("SELECT data FROM config WHERE k='plates'").fetchone()
        self.seed=json.loads(row[0]) if row else {p:dict(enabled=True,note='原始正式名單') for p in pc.WHITELIST}
        self.send=send
        self.image=image
        self.camera=camera
        self.sent_ticket=None
        self.sent_plate=''
        self.sent_version=''
        self.feedback='等待入口觸發'
        self.boot=secrets.token_hex(12)
        self.seq=0
        self.ride=self.plate=self.version=self.target=''
        self.ack=self.job=self.net=self.prev=self.lastpost=None
        self.armed=self.active=self.done=False
        self.list_start=self.nextpost=self.first=self.scan_at=time.monotonic()
        self.history=[]
        self.pool=ThreadPoolExecutor(max_workers=2)
        self.seen=set()
        self.partial=b''
        self.ocr_ticket=''
        self.last_error=None
        self.pairs={}
        for name,data in self.db.execute("SELECT k,data FROM config WHERE k='pairs'"):
            self.pairs=json.loads(data)

        self.spots=Spots(self)
        self.cleared=''
        self.display_id=''
        self.display_enabled=False
        self.display_visible=False
        self.upload=None
        self.closing=self.done=False

    def occupied(self,plate):
        matched=set(self.pairs.values())
        for key,data in self.db.execute('SELECT k,data FROM journal'):
            if key in matched:
                continue
            x=json.loads(data)
            if x['direction']=='IN' and x['plate']==plate and x['test']==bool(self.image):
                return True
        return False

    def write(self,line):
        packet=(line+'\r\n').encode('ascii')
        if self.port.write(packet)!=len(packet):
            raise OSError('USB 寫入不完整')

    def poll(self):
        raw=self.port.read(min(8192,self.port.in_waiting))
        lines=(self.partial+raw).split(b'\n')
        self.partial=lines.pop()
        if len(self.partial)>256:
            self.partial=b''
        for line in lines:
            items=line.decode('ascii','ignore').split()
            if items[:2]==['#ZP1','LIST'] and items[2:]==[self.target]:
                self.version=self.target
                print('ESP32 已確認白名單版本',self.version,flush=True)
            elif items[:2]==['#ZP1','OK'] and items[2:]==[self.ride,self.plate] and self.armed:
                self.active=True
                self.ack=dict(id=self.openid,result='OPEN')
            elif items[:2]==['#ZP1','NO'] and items[2:]==[self.ride] and self.armed:
                self.ack=dict(id=self.openid,result='FAILED')
            elif items[:2]==['#ZP1','ACCEPT'] and items[2:]==[self.ride] and self.active:
                self.closing=True
            elif items[:2]==['#ZP1','STATE']:
                self.buffer=line+b'\n'
                # 沿用已驗證的狀態解析，逐行保留 OPEN 到 CLOSING 的邊緣。
                self.parse_lines()
                if self.status and self.prev!=self.status:
                    self.transition()
                    self.prev=self.status

    def transition(self):
        phase,direction,ticket,_,_,a,b,passed=self.status
        if phase=='WAIT' and self.ride!=ticket:
            self.feedback='請保持車牌穩定，正在辨識'
            self.ride=ticket
            self.plate=''
            self.armed=self.active=self.done=self.closing=False
            self.scan_at=time.monotonic()+.35
        elif phase=='OPEN' and direction=='OUT' and not self.ride:
            self.ride=secrets.token_hex(12)
            self.plate=''
            self.done=self.active=self.closing=False
        elif phase=='CLOSING' and self.ride and passed=='1' and a==b=='0':
            if self.closing:
                self.ack=dict(id=self.closeid,result='CLOSE')
                self.closing=False
            if not self.done and (direction=='OUT' or (direction=='IN' and self.active)):
                event=dict(key=self.ride,plate=self.plate if direction=='IN' else '',direction=direction,
                           at=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ'),test=bool(self.image))
                with self.db:
                    self.spots.complete(event,time.monotonic())
                    self.db.execute('INSERT OR IGNORE INTO journal VALUES(?,?,0)',(self.ride,json.dumps(event)))
                self.done=True
                self.history.append(event)
                print('通行完成',direction,event['plate'],flush=True)
        elif phase in ('CLOSED','EXPIRED','CONFLICT','CANCEL','FULL','INIT'):
            self.ride=self.plate=''
            self.active=self.armed=self.done=self.closing=False

    def payload(self):
        self.seq+=1
        data=snapshot(self.status,self.boot,self.seq)
        data['owners']=dict(self.spots.owners)
        if self.camera:
            data['screen']=dict(id=self.display_id,visible=self.display_visible)
        data.update(cleared=self.cleared,ready=self.db.execute('SELECT 1 FROM journal WHERE sent=0 LIMIT 1').fetchone() is None)
        data.update(usb=dict(phase=self.status[0],direction=self.status[1],ride=self.ride,
                           plate=self.plate,passed=self.status[-1]=='1',test=bool(self.image),
                             remote=self.active,version=self.version),ack=self.ack)
        if not self.target:
            data.update(seed=self.seed,initialized=True)
        row=self.db.execute('SELECT data FROM journal WHERE sent=0 ORDER BY rowid LIMIT 1').fetchone()
        if row:
            data['crossing']=json.loads(row[0])
            key=data['crossing']['key']
            if key in self.pairs:
                data['crossing']['paired']=self.pairs[key]
        self.upload=row[0] if row else None
        return data

    def apply(self,response,elapsed):
        if response.get('accepted') is not True:
            raise ValueError('網站未接受狀態')
        screen=response.get('screen')
        if self.camera and screen and screen['id']!=self.display_id:
            self.display_enabled=screen['enabled']
            self.display_id=screen['id']
            self.nextpost=0
        clear=response.get('clear')
        if clear and clear['id']!=self.cleared:
            keys=set(clear['keys'])
            with self.db:
                self.db.executemany('DELETE FROM journal WHERE k=?',[(k,) for k in keys])
                self.pairs={k:v for k,v in self.pairs.items() if k not in keys and v not in keys}
                self.db.execute("INSERT OR REPLACE INTO config VALUES('pairs',?)",(json.dumps(self.pairs),))
                self.spots.owners={s:k for s,k in self.spots.owners.items() if k not in keys}
                self.spots.save()
            self.spots.waiting={k:t for k,t in self.spots.waiting.items() if k not in keys}
            self.spots.left.clear()
            self.history[:]=[x for x in self.history if x['key'] not in keys]
            self.cleared=clear['id']
            self.nextpost=0
        saved=response.get('saved')
        pairs=response.get('pairs',{})
        if pairs and any(self.pairs.get(k)!=v for k,v in pairs.items()):
            self.pairs.update(pairs)
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO config VALUES('pairs',?)",(json.dumps(self.pairs),))
        if saved:
            with self.db:
                self.db.execute('UPDATE journal SET sent=1 WHERE k=? AND data=?',(saved,self.upload))
            self.nextpost=time.monotonic()+.1
        version=response['version']
        if not pc.re.fullmatch('[0-9a-f]{24}',version):
            raise ValueError('無效名單版本')
        if self.target!=version or (not self.version and time.monotonic()-self.list_start>6):
            items=response['plates']
            if len(items)>100 or not all(pc.PLATE_PATTERN.fullmatch(p) and type(x['enabled']) is bool for p,x in items.items()):
                raise ValueError('名單格式異常')
            self.version=''
            self.target=version
            self.seed=items
            self.list_start=time.monotonic()
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO config VALUES('plates',?)",(json.dumps(items),))
                if response.get('restore'):
                    self.db.execute('UPDATE journal SET sent=0')
            enabled=[p for p,x in items.items() if x['enabled']]
            self.write('#ZP1 BEGIN '+version)
            for plate in enabled:
                self.write('#ZP1 ADD '+plate)
            self.write('#ZP1 COMMIT '+str(len(enabled)))
            return
        cmd=response.get('command')
        if self.ticket() and self.plate:
            if self.occupied(self.plate) or response.get('duplicate') is True:
                self.feedback='重複進入，不能進入'
                return
            if (response.get('duplicate') is not False or response.get('ride')!=self.ride
                    or response.get('plate')!=self.plate or self.db.execute('SELECT 1 FROM journal WHERE sent=0 LIMIT 1').fetchone()):
                self.feedback='等待在場紀錄同步'
                return
        if (self.camera and not cmd and not self.armed and self.plate and self.ride
                and self.sent_ticket==self.ride==self.ocr_ticket==self.ticket()
                and self.sent_plate==self.plate and self.version==version==self.sent_version
                and elapsed<=2 and self.camera.ready()):
            if not items_enabled(response['plates'],self.plate):
                self.feedback='非白名單，拒絕入場'
                return
            cmd=dict(id=secrets.token_hex(10),ride=self.ride,version=version,plate=self.plate,action='OPEN')
        if not cmd or cmd['id'] in self.seen:
            return
        self.seen.add(cmd['id'])
        self.ack=dict(id=cmd['id'],result='FAILED')
        if elapsed>2 or not self.online() or cmd['ride']!=self.ride or cmd['version']!=self.version:
            return
        if cmd['action']=='OPEN' and self.ticket()==self.ride and self.plate and cmd['plate']==self.plate and not self.armed and self.seed.get(self.plate,{}).get('enabled'):
            if self.camera and (not self.camera.ready() or not items_enabled(response['plates'],self.plate)):
                return
            self.armed=True
            self.feedback='白名單符合，等待板端確認'
            self.openid=cmd['id']
            self.ack=None
            self.write('#ZP1 AUTH '+self.ride+' '+self.plate)
        elif cmd['action']=='CLOSE' and self.active and self.status[0]=='OPEN' and self.status[5:]==('0','0','1'):
            self.closeid=cmd['id']
            self.ack=None
            self.write('#ZP1 CLOSE '+self.ride)

    def step(self):
        self.poll()
        now=time.monotonic()
        if not self.online():
            if self.status or now-self.first>6:
                raise RuntimeError('USB 回報中斷')
            return
        self.spots.observe(self.status[4],now)
        if self.job and self.job.done():
            if self.ticket()==self.ocr_ticket:
                try:
                    self.plate=self.job.result()
                except Exception as e:
                    print('辨識失敗',type(e).__name__)
                print('OCR',pc.display_plate(self.plate),flush=True)
                self.feedback='等待同步核對' if self.plate else '未辨識，請清空入口後重試'
            self.job=None
        if self.ticket() and not self.job and self.ocr_ticket!=self.ride and now>=self.scan_at:
            self.ocr_ticket=self.ride
            self.job=self.pool.submit(self.camera.scan) if self.camera else self.pool.submit(scan,self.image)
        if self.net and self.net.done():
            try:
                result=self.net.result()
            except (OSError,ValueError) as exc:
                reason=getattr(exc,'code',type(exc).__name__)
                if self.last_error!=reason:
                    print('網站同步中斷',reason,flush=True)
                self.last_error=reason
                self.nextpost=now+2
                if reason==400:
                    self.target=self.version=''
            else:
                self.last_error=None
                self.apply(result,now-self.sent_at)
            self.net=None
        sig=(self.status,self.version,self.plate,self.ack,self.display_visible,self.display_id)
        if not self.net and (now>=self.nextpost or (not self.last_error and self.lastpost!=sig)):
            self.lastpost=sig
            self.sent_at=now
            self.sent_ticket,self.sent_plate,self.sent_version=self.ticket(),self.plate,self.version
            self.net=self.pool.submit(self.send,self.payload())
            self.nextpost=now+(.5 if self.ride else 2)

    def run(self):
        try:
            while True:
                self.step()
                time.sleep(.02)
        finally:
            self.pool.shutdown()
            self.db.close()

def items_enabled(items,plate):
    return bool(pc.PLATE_PATTERN.fullmatch(plate) and items.get(plate,{}).get('enabled') is True)

if __name__=='__main__':
    from device_setup import token
    args=argparse.ArgumentParser()
    args.add_argument('--port',default='COM5')
    args.add_argument('--supervised',action='store_true',required=True)
    mode=args.add_mutually_exclusive_group(required=True)
    mode.add_argument('--image',type=pc.Path)
    mode.add_argument('--camera',action='store_true')
    opts=args.parse_args()
    if opts.image and not opts.image.is_file():
        args.error('找不到測試圖')
    key=token()
    def run(port):
        Live(port,opts.image,ROOT/'usb-journal.sqlite',lambda d:exchange(REMOTE,key,d)).run()
    start(opts.port,run,managed=True)
