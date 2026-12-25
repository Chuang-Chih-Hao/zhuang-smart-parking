"""以獨立資料庫確認網站與 USB 的欄位轉換。"""
import os, sys, secrets
from datetime import timedelta
import pytest
from parking_bridge import ROOT, snapshot
sys.path.insert(0,str(ROOT))
os.environ['DATABASE_URL']='sqlite:///:memory:'
from app import create_app
from parking.models import SystemState, utcnow

@pytest.fixture
def site():
    key=secrets.token_hex(32)
    app=create_app(dict(TESTING=True,DEVICE_TOKEN=key,DATABASE_URL='sqlite:///:memory:',SEED_DEMO=False))
    ctl=app.extensions['parking_controller']
    ctl.mode('HARDWARE')
    yield app.test_client(),ctl,{'Authorization':'Bearer '+key}
    ctl.engine.dispose()

@pytest.mark.parametrize('mask',range(16))
def test_spaces(site,mask):
    c,ctl,headers=site
    bits=f'{mask:04b}'
    msg=snapshot(('WAIT','-','hidden',str(bits.count('0')),bits,'1','0','0'),'testboot',1)
    assert set(msg)=={'sensors','gate','boot_id','sequence'}
    assert set(msg['sensors'])=={'P1','P2','P3','P4','A','B'}
    assert c.post('/api/device/state',json=msg,headers=headers).json['accepted']
    s=c.get('/api/public/status').json
    assert s['device_online'] and s['available']==bits.count('0')
    assert ctl.status()['sensors']['A'] and not ctl.status()['sensors']['B']
    assert not ctl.records()

def test_replay_offline(site):
    c,ctl,headers=site
    msg=snapshot(('HOLD','OUT','-', '4','0000','0','1','1'),'testboot',2)
    assert c.post('/api/device/state',json=msg).status_code==401
    assert c.post('/api/device/state',json=msg,headers=headers).json['accepted']
    assert not c.post('/api/device/state',json=msg,headers=headers).json['accepted']
    assert ctl.status()['gate']=='OPEN' and ctl.status()['sensors']['B']
    with ctl.Session.begin() as db:
        db.get(SystemState,1).device_last_seen=utcnow()-timedelta(seconds=15)
    assert not c.get('/api/public/status').json['device_online']

def test_invalid():
    with pytest.raises(ValueError):
        snapshot(('OPEN','IN','-','4','1000','0','0','1'),'testboot',1)
