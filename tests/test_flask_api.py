"""Flask integration tests; skipped only in an environment without Flask installed."""
import re
import pytest
flask = pytest.importorskip('flask')
from app import create_app

@pytest.fixture
def client(tmp_path):
    app=create_app({'TESTING':True, 'APP_ENV':'development','SECRET_KEY':'a-test-only-secret',
                    'ADMIN_PASSWORD':'secure-local-test-password','DATABASE_URL':'sqlite:///'+str(tmp_path/'api.db'),
                    'DEVICE_TOKEN':'test-device-token','CAMERA_TOKEN':'test-camera-token','SEED_DEMO':True})
    return app.test_client()

def authenticate(client):
    page=client.get('/login')
    token=re.search(rb'name="csrf" value="([^"]+)"',page.data).group(1).decode()
    response=client.post('/login',data={'password':'secure-local-test-password','csrf':token})
    assert response.status_code==302
    with client.session_transaction() as sess:
        return {'X-CSRF-Token':sess['csrf']}

def test_public_is_redacted(client):
    response=client.get('/api/public/status')
    assert response.status_code==200
    assert 'last_plate' not in response.json
    assert 'available' in response.json
    assert client.get('/api/status').status_code==401

def test_requires_csrf(client):
    authenticate(client)
    assert client.post('/api/sim/sensors',json={'sensor':'A','detected':True}).status_code==403

def test_browser_sim_flow(client):
    headers=authenticate(client)
    def post(path,data):
        response=client.post(path,json=data,headers=headers)
        assert response.status_code==200, response.json
        return response.json
    post('/api/sim/sensors',{'sensor':'A','detected':True})
    post('/api/passage/authorize',{'plate':'ABC-1234'})
    post('/api/gate/open',{'plate':'ABC-1234'})
    post('/api/sim/sensors',{'sensor':'B','detected':True})
    post('/api/sim/sensors',{'sensor':'A','detected':False})
    post('/api/sim/sensors',{'sensor':'B','detected':False})
    assert client.get('/api/status',headers=headers).json['active_visits']==1

def test_device_token(client):
    unauth=client.post('/api/device/state',json={'boot_id':'testboot12','sequence':1,'sensors':{}})
    assert unauth.status_code==401
    headers=authenticate(client)
    assert client.post('/api/mode',json={'mode':'HARDWARE'},headers=headers).status_code==200
    result=client.post('/api/device/state',json={'boot_id':'testboot12','sequence':1,
            'sensors':{'P1':True},'gate':'CLOSED'},headers={'Authorization':'Bearer test-device-token'})
    assert result.status_code==200
    assert client.get('/api/status',headers=headers).json['occupied']==1


def test_reset_all_requires_csrf_and_confirmation(client):
    headers=authenticate(client)
    assert client.post('/api/sim/reset-all',json={'confirmation':'RESET_SIM_ALL'}).status_code==403
    assert client.post('/api/sim/reset-all',json={},headers=headers).status_code==400
    client.post('/api/plates',json={'plate':'ZZZ-5555'},headers=headers)
    result=client.post('/api/sim/reset-all',json={'confirmation':'RESET_SIM_ALL'},headers=headers)
    assert result.status_code==200
    assert len(client.get('/api/plates',headers=headers).json['items'])==10
    assert client.get('/api/records',headers=headers).json['items']==[]


def test_no_open_without_valid_whitelisted_plate(client):
    headers=authenticate(client)
    def post(path,data):
        return client.post(path,json=data,headers=headers)
    assert post('/api/sim/sensors',{'sensor':'A','detected':True}).status_code==200
    assert post('/api/passage/authorize',{'plate':'XYZ-9999'}).status_code==400
    assert post('/api/gate/open',{'plate':'XYZ-9999'}).status_code==400
    assert client.get('/api/status',headers=headers).json['gate']=='CLOSED'
    assert post('/api/passage/authorize',{'plate':'ABC-1234'}).status_code==200
    assert post('/api/gate/open',{'plate':'XYZ-9999'}).status_code==400
    assert client.get('/api/status',headers=headers).json['gate']=='CLOSED'


def test_sim_complete_passage_api_creates_entry_and_exit(client):
    headers=authenticate(client)
    def post(path,body):
        response=client.post(path,json=body,headers=headers)
        assert response.status_code==200, response.json
        return response.json
    assert client.post('/api/sim/complete-passage',json={},headers=headers).status_code==400
    post('/api/sim/sensors',{'sensor':'A','detected':True})
    post('/api/passage/authorize',{'plate':'ABC-1234'})
    post('/api/gate/open',{'plate':'ABC-1234'})
    result=post('/api/sim/complete-passage',{})
    assert result['direction']=='ENTRY' and result['recorded']
    assert len(client.get('/api/records',headers=headers).json['items'])==1
    post('/api/gate/close',{})
    post('/api/sim/sensors',{'sensor':'B','detected':True})
    post('/api/passage/authorize',{'plate':'ABC-1234'})
    post('/api/gate/open',{'plate':'ABC-1234'})
    result=post('/api/sim/complete-passage',{})
    assert result['direction']=='EXIT'
    assert client.get('/api/records',headers=headers).json['items'][0]['left_at'] is not None
    assert client.get('/api/status',headers=headers).json['active_visits']==0

def test_usb_access(client):
    for url in ('/api/usb','/api/usb/history'):
        assert client.get(url).status_code==401
    assert client.post('/api/usb/sync',json={}).status_code==401
    headers=authenticate(client)
    for name in ('control','plate','match'):
        assert client.post('/api/usb/'+name,json={}).status_code==403
    assert client.post('/api/usb/control',headers=headers,json={'action':'OPEN'}).status_code==400
    assert client.post('/api/sim/sensors',headers=headers,json={'sensor':'S','detected':True}).status_code==400

def test_usb_revoke(client):
    headers=authenticate(client)
    client.post('/api/mode',json={'mode':'HARDWARE'},headers=headers)
    dev={'Authorization':'Bearer test-device-token'}
    data=dict(boot_id='testboot12',gate='CLOSED',sequence=1,
              sensors=dict(P1=False,P2=False,P3=False,P4=False,A=True,B=False),
              seed={'XYZ9876':dict(enabled=True,note='test')},
              usb=dict(phase='WAIT',direction='-',ride='b'*20,plate='XYZ9876',passed=False,
                       test=True,remote=False,version=''))
    def sync():
        r=client.post('/api/usb/sync',headers=dev,json=data)
        assert r.status_code==200,r.json
        data['sequence']+=1
        return r.json
    data['usb']['version']=sync()['version']
    sync()
    cmd=dict(ride='b'*20,action='OPEN',plate='XYZ9876')
    assert client.post('/api/usb/control',headers=headers,json=cmd).status_code==200
    assert client.post('/api/usb/plate',headers=headers,json=dict(plate='XYZ9876',enabled=False)).status_code==200
    assert sync()['command'] is None
    assert client.post('/api/usb/control',headers=headers,json=cmd).status_code==400
    assert client.get('/api/usb/history').json['items']==[]
    assert 'XYZ' not in client.get('/api/public/status').text

def test_duplicate_wait_and_verified_exit(client):
    admin=authenticate(client)
    assert client.post('/api/mode',json={'mode':'HARDWARE'},headers=admin).status_code==200
    data=dict(boot_id='testboot13',gate='CLOSED',sequence=1,
              sensors=dict(P1=False,P2=False,P3=False,P4=False,A=True,B=False),
              seed={'XYZ9876':dict(enabled=True,note='test')},
              usb=dict(phase='WAIT',direction='-',ride='f'*20,plate='XYZ9876',passed=False,
                       test=False,remote=False,version=''))
    def sync(event=None):
        data['crossing']=event
        res=client.post('/api/usb/sync',headers={'Authorization':'Bearer test-device-token'},json=data)
        assert res.status_code==200,res.json
        data['sequence']+=1
        data['usb']['version']=res.json['version']
        return res.json
    entry=dict(key='a'*20,plate='XYZ9876',direction='IN',at='2026-12-25T12:00:00.000000Z',test=False)
    out=dict(key='b'*20,plate='',direction='OUT',at='2026-12-25T12:01:00.000000Z',test=False)
    assert sync(entry)['duplicate']
    assert sync(entry)['duplicate']
    assert sync(out)['duplicate']
    assert client.get('/api/usb').json['duplicate']
    cmd=dict(action='OPEN',ride='f'*20,plate='XYZ9876')
    assert '重複進入' in client.post('/api/usb/control',json=cmd,headers=admin).json['error']
    assert len(client.get('/api/usb/history').json['items'])==2
    assert client.post('/api/usb/match',headers=admin,json=dict(entry=entry['key'],exit=out['key'])).status_code==200
    assert not sync()['duplicate']
    assert client.post('/api/usb/control',json=cmd,headers=admin).status_code==200


def test_clear_sim_records_only(client):
    headers=authenticate(client)
    from parking.models import Visit,Plate,utcnow
    ctl=client.application.extensions['parking_controller']
    with ctl.Session.begin() as db:
        db.add(Visit(plate='ABC-1234',entered_at=utcnow()))
        before=db.query(Plate).count()
    result=client.post('/api/records/clear',headers=headers,json=dict(mode='SIM',confirm='DELETE_ALL'))
    assert result.json['count']>=1
    with ctl.Session() as db:
        assert db.query(Visit).count()==0
        assert db.query(Plate).count()==before>0


def test_public_console(tmp_path):
    app=create_app(dict(TESTING=True, PUBLIC_CONSOLE=True, APP_ENV='production',
                        SECRET_KEY='temporary-test-only', ADMIN_PASSWORD='',
                        DATABASE_URL='sqlite:///'+(tmp_path/'public.db').as_posix()))
    c=app.test_client()
    assert c.get('/login').status_code==302
    page=c.get('/',base_url='https://localhost')
    assert page.status_code==200 and '公開控制台' in page.get_data(as_text=True)
    assert b'id="logout"' not in page.data
    assert c.get('/api/status',base_url='https://localhost').status_code==200
    assert c.post('/api/sim/reset',base_url='https://localhost').status_code==403
    with c.session_transaction(base_url='https://localhost') as sess:
        headers={'X-CSRF-Token':sess['csrf']}
    assert c.post('/api/sim/reset',headers=headers,base_url='https://localhost').status_code==200
    assert c.post('/api/usb/sync',headers=headers,json={}).status_code==401
