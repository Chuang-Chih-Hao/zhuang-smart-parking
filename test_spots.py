from test_duplex import Live,Virtual,create_app
import pytest

@pytest.fixture
def system(tmp_path):
    link=Live(Virtual(),None,tmp_path/'pc.db',None)
    link.status=('CLOSED','-','-','4','0000','0','0','0')
    link.spots.observe('0000',0)
    app=create_app(dict(TESTING=True,APP_ENV='development',DATABASE_URL='sqlite:///'+(tmp_path/'web.db').as_posix(),DEVICE_TOKEN='device-test-token'))
    app.extensions['parking_controller'].mode('HARDWARE')
    web=app.test_client()
    with web.session_transaction() as sess:
        sess.update(admin=True,csrf='test')
    def sync(data=None):
        r=web.post('/api/usb/sync',json=data or link.payload(),headers={'Authorization':'Bearer device-test-token'})
        assert r.status_code==200,r.json
        link.apply(r.json,0)
        return r.json
    sync()
    yield link,web,sync
    link.db.close()
    link.pool.shutdown()

def move(link,bits,t):
    link.spots.observe(bits,t)
    link.spots.observe(bits,t+1)

def cross(link,n,plate=''):
    link.ride=('%024x'%n)
    link.plate=plate
    link.active=True
    bits=link.spots.raw
    link.status=('CLOSING','IN' if plate else 'OUT','-',str(bits.count('0')),bits,'0','0','1')
    link.transition()
    link.status=('CLOSED','-','-','4','0000','0','0','0')
    link.transition()

def test_reverse(system):
    import time
    l,w,sync=system
    t=time.monotonic()-10
    cross(l,1,'KLD5812')
    req=l.payload()
    move(l,'0100',t)
    sync(req)
    sync()
    cross(l,2,'PFG5316')
    move(l,'0101',t+2)
    sync()
    move(l,'0100',t+4)
    assert l.occupied('PFG5316')
    cross(l,3)
    sync()
    assert not l.occupied('PFG5316') and l.occupied('KLD5812')
    move(l,'0000',t+6)
    cross(l,4)
    sync()
    exits=[x for x in w.get('/api/usb/history').json['items'] if x['direction']=='OUT']
    assert [(x['spot'],x['plate']) for x in exits]==[('P2','KLD5812'),('P4','PFG5316')]
    assert all(x['auto'] for x in exits)

def test_clear(system):
    l,w,sync=system
    cross(l,1,'KLD5812')
    sync()
    sync()
    l.db.execute('UPDATE journal SET sent=0')
    old=l.payload()
    data=dict(mode='HARDWARE',confirm='DELETE_ALL')
    url='/api/records/clear'
    h={'X-CSRF-Token':'test'}
    assert w.post(url,json=data).status_code==403
    assert w.post(url,json={},headers=h).status_code==400
    assert w.post(url,json=data,headers=h).json['count']==1
    sync(old)
    assert not l.occupied('KLD5812')
    assert not sync()['clear']
    assert w.get('/api/usb/history').json['items']==[]
    assert len(w.get('/api/usb').json['plates'])==5

def test_ambiguous(system):
    import time
    l,_,_=system
    t=time.monotonic()
    cross(l,1,'KLD5812')
    move(l,'1100',t)
    move(l,'0000',t+2)
    cross(l,2)
    assert not l.pairs

def test_early_and_bounce(system):
    import time
    l,_,_=system
    t=time.monotonic()-10
    l.status=('OPEN','IN','-','4','0000','0','0','1')
    l.active=True
    l.ride='%024x'%1
    move(l,'1000',t)
    cross(l,1,'KLD5812')
    assert l.history[0]['spot']=='P1'
    l.spots.observe('0000',t+2)
    move(l,'1000',t+2.2)
    assert not l.spots.left
    move(l,'0000',t+5)
    cross(l,2)
    assert l.history[-1]['plate']=='KLD5812'



def test_restart(system):
    from spots import Spots
    import time
    l,_,_=system
    t=time.monotonic()-10
    cross(l,1,'KLD5812')
    move(l,'0010',t)
    l.spots=Spots(l)
    move(l,'0010',t+2)
    move(l,'0000',t+4)
    cross(l,2)
    assert l.history[-1]['spot']=='P3'

def test_unknown_start(system):
    from spots import Spots
    import time
    l,_,_=system
    t=time.monotonic()-10
    l.spots=Spots(l)
    move(l,'0010',t)
    move(l,'0000',t+2)
    cross(l,1)
    assert not l.pairs


def test_move_and_exit(system):
    import time
    l,w,sync=system
    t=time.monotonic()-12
    cross(l,1,'KLD5812')
    move(l,'1000',t)
    l.status=('CLOSED','-','-','3','1000','0','0','0')
    sync()
    assert w.get('/api/usb').json['parked']=={'P1':'KLD5812'}
    move(l,'0000',t+2)
    move(l,'0010',t+4)
    l.status=('CLOSED','-','-','3','0010','0','0','0')
    sync()
    assert w.get('/api/usb').json['parked']=={'P3':'KLD5812'}
    assert w.get('/api/usb/history').json['items'][0]['route']==['P1','P3']
    move(l,'0000',t+6)
    cross(l,2)
    sync()
    assert l.history[-1]['spot']=='P3' and not l.occupied('KLD5812')
    assert w.get('/api/usb').json['parked']=={}
    events=w.get('/api/status').json['events']
    assert sum(e['kind']=='PASS' for e in events)==2
    assert sum(e['kind']=='MOVE' for e in events)==1

def test_reject_alert(system):
    l,w,sync=system
    l.ride='1'*24
    l.plate='KLD5812'
    l.status=('WAIT','-',l.ride,'4','0000','1','0','0')
    sync()
    sync()
    events=w.get('/api/status').json['events']
    assert sum('非白名單' in e['message'] for e in events)==1

def test_screen(system):
    l,w,sync=system
    l.camera=object()
    sync()
    for enabled in [True,False]:
        data={'enabled':enabled}
        assert w.post('/api/usb/screen',json=data).status_code==403
        assert w.post('/api/usb/screen',json=data,headers={'X-CSRF-Token':'test'}).status_code==200
        assert sync()['command'] is None
        assert l.display_enabled==enabled
        l.display_visible=enabled
        assert sync()['screen'] is None
        assert w.get('/api/usb').json['current']['screen']['visible']==enabled

def test_deck():
    from handheld import Deck,ROOT
    paths=list(ROOT.glob('車牌辨識_*/*.png'))
    assert len(paths)==10
    deck=Deck(paths)
    images=[deck.draw() for _ in range(20)]
    assert set(images[:10])==set(images[10:])==set(paths)
    assert images[9]!=images[10]
