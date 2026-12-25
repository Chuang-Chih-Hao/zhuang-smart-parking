"""雙向驗收。預設只使用記憶體模型，指定 --supervised 才會實際轉動 SG90。"""
import os,sys,time,tempfile,secrets,threading
from pathlib import Path
import pytest
from usb_live import Live,ROOT,exchange,start
from verify_usb import USB,STIM
from esp32.main import Gate
sys.path.insert(0,str(ROOT))
os.environ['DATABASE_URL']='sqlite:///:memory:'
from app import create_app
from werkzeug.serving import make_server

class Virtual:
    def __init__(self):
        self.pulses=[]
        self.g=Gate(self.pulses.append)
        self.g.managed=True
        self.g.allowed=()
        self.stim='CLEAR'
        self.buf=b''
    def tick(self,line=''):
        a,b=self.stim=='ENTRY',self.stim=='EXIT'
        r=self.g.update(int(time.monotonic()*1000),a,b,4,line)
        self.buf+=((r+'\n' if r else '')+self.g.status([False]*4,a,b)+'\n').encode()
    @property
    def in_waiting(self):
        self.tick()
        return len(self.buf)
    def read(self,n):
        out,self.buf=self.buf[:n],self.buf[n:]
        return out
    def write(self,data):
        line=data.decode().strip()
        if line.startswith('TEST '):
            self.stim=line.split()[1]
        else:
            self.tick(line)
        return len(data)

def cycle(port):
    with tempfile.TemporaryDirectory() as tmp:
        key=secrets.token_hex(24)
        app=create_app(dict(TESTING=True,APP_ENV='development',DATABASE_URL='sqlite:///'+(Path(tmp)/'db.sqlite').as_posix(),DEVICE_TOKEN=key))
        ctl=app.extensions['parking_controller']
        ctl.mode('HARDWARE')
        web=app.test_client()
        with web.session_transaction() as sess:
            sess.update(admin=True,csrf='test')
        def post(path,data,code=200):
            r=web.post('/api/usb/'+path,json=data,headers={'X-CSRF-Token':'test'})
            assert r.status_code==code,(r.status_code,r.json)
        server=make_server('127.0.0.1',0,app)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        url='http://127.0.0.1:'+str(server.server_port)
        link=Live(port,ROOT/'車牌辨識_白名單/AMH-8306.png',Path(tmp)/'test.db',lambda d:exchange(url,key,d))
        def wait(cond,seconds=12):
            until=time.monotonic()+seconds
            while time.monotonic()<until:
                link.step()
                if cond():return
                time.sleep(.025)
            raise AssertionError((link.status,link.version,link.last_error,link.ack))
        def status():return web.get('/api/usb').json
        def records():return web.get('/api/usb/history').json['items']
        def state(s):return link.status and link.status[0]==s
        try:
            wait(lambda: state('CLOSED') and status()['synced'])
            assert len(status()['plates'])==5
            post('plate',dict(plate='MNX-9378',enabled=True),400)
            post('plate',dict(plate='AMH-8306',enabled=False))
            wait(lambda:status()['synced'] and not link.seed['AMH8306']['enabled'])
            link.write('TEST ENTRY')
            wait(lambda:status()['current'].get('plate')=='AMH8306')
            cmd=dict(action='OPEN',plate=link.plate,ride=link.ride)
            post('control',cmd,400)
            assert state('WAIT')
            post('plate',dict(plate='AMH-8306',enabled=True))
            wait(lambda:status()['synced'] and link.seed['AMH8306']['enabled'])
            post('control',dict(cmd,ride='a'*20),400)
            post('control',dict(cmd,plate='AVN3851'),400)
            post('control',cmd)
            post('control',cmd,400)
            wait(lambda:state('OPEN') and status()['current']['remote'])
            assert not records()
            post('control',dict(cmd,action='CLOSE'),400)
            link.write('TEST EXIT')
            wait(lambda:link.status[-1]=='1')
            post('control',dict(cmd,action='CLOSE'),400)
            link.write('TEST CLEAR')
            t=time.monotonic()
            wait(lambda: not link.status[6]=='1' and not ctl.status()['sensors']['B'])
            post('control',dict(cmd,action='CLOSE'))
            wait(lambda:state('CLOSING'),6)
            assert 2<=time.monotonic()-t<6 and link.ack['result']=='CLOSE'
            wait(lambda:state('CLOSED') and len(records())==1)
            assert records()[0]['plate']=='AMH8306'
            link.write('TEST ENTRY')
            wait(lambda:state('WAIT') and status()['duplicate'] and link.feedback=='重複進入，不能進入')
            post('control',dict(cmd,ride=link.ride),400)
            assert state('WAIT') and len(records())==1 and not link.armed
            link.write('TEST CLEAR')
            wait(lambda:state('CLOSED'))
            link.write('TEST EXIT')
            wait(lambda:state('OPEN') and link.status[1]=='OUT')
            link.write('TEST ENTRY')
            wait(lambda:link.status[-1]=='1')
            link.write('TEST CLEAR')
            wait(lambda:state('CLOSED') and len(records())==2)
            exit,entry=records()
            assert exit['plate']=='' and exit['test'] and entry['test']
            assert link.occupied('AMH8306')
            post('match',dict(entry=entry['key'],exit=exit['key']))
            post('match',dict(entry=entry['key'],exit=exit['key']),400)
            assert records()[0]['plate']=='AMH8306'
            wait(lambda:not link.occupied('AMH8306'))
            with link.db:link.db.execute('UPDATE journal SET sent=0')
            wait(lambda:not link.db.execute('SELECT count(*) FROM journal WHERE sent=0').fetchone()[0])
            assert len(records())==2
            print('DUPLEX PASS',link.status,flush=True)
        finally:
            link.pool.shutdown()
            link.db.close()
            server.shutdown()
            server.server_close()
            ctl.engine.dispose()

def test_virtual():
    port=Virtual()
    cycle(port)
    assert port.pulses==[1000,2000,1000,2000,1000]

def test_fallback():
    g=Gate(lambda us:None)
    g.state='OPEN'
    g.remote=g.passed=True
    g.ride='a'*20
    for t in (0,100,12099):
        g.update(t,False,False,4)
        assert g.state=='OPEN'
    g.update(12100,False,False,4)
    assert g.state=='CLOSING'
    g.update(12101,True,False,4)
    assert g.state=='HOLD'

def test_partial_list():
    g=Gate(lambda us:None)
    g.managed=True
    for s in ['BEGIN '+'a'*24,'ADD AMH8306','COMMIT 2']:
        g.update(0,False,False,4,'#ZP1 '+s)
    assert not g.allowed

if __name__=='__main__' and sys.argv[1:]==['--supervised','COM5']:
    src=(USB/'esp32/main.py').read_text(encoding='utf8')
    src=src.replace('    rx = Receiver()', "    testing, stimulus = True, 'CLEAR'\n    rx = Receiver()")
    marker='            reply = gate.update'
    assert src.count(marker)==1
    src=src.replace(marker,STIM+marker)
    start('COM5',cycle,managed=True,test_source=src.encode())
