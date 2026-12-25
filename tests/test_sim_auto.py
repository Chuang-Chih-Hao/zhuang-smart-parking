"""SIM regression and isolation tests. No devices or production endpoints."""
from concurrent.futures import ThreadPoolExecutor
import pytest
from app import create_app, mount_sim
from parking.core import ParkingController, SIM_DEFAULTS
from parking.models import DeviceCommand, SystemState, Visit

@pytest.fixture
def ctl(tmp_path):
    c=ParkingController('sqlite:///'+(tmp_path/'sim.db').as_posix())
    yield c
    c.engine.dispose()

def clean(s):
    assert s['phase']=='IDLE' and s['gate']=='CLOSED'
    assert not s['sensors']['A'] and not s['sensors']['B']
    assert not s['direction'] and not s['permit_plate']
    assert s['available']+s['occupied']==4

def test_full_reverse_order_and_reentry(ctl):
    for i,p in enumerate(SIM_DEFAULTS[:4],1):
        assert ctl.sim_auto('ENTRY',p)['spot']=='P'+str(i)
        clean(ctl.status())
        assert ctl.status()['available']==4-i
    with pytest.raises(ValueError,match='已滿'):
        ctl.sim_auto('ENTRY','AMH8306')
    for i in (3,1,4,2):
        p=SIM_DEFAULTS[i-1]
        assert ctl.sim_auto('EXIT',p)['spot']=='P'+str(i)
        assert not ctl.status()['sensors']['P'+str(i)]
        clean(ctl.status())
    assert ctl.status()['available']==4 and all(r['left_at'] for r in ctl.records())
    assert ctl.sim_auto('ENTRY','abc1234')['plate']=='ABC-1234'

@pytest.mark.parametrize('direction,plate',[('ENTRY','AZR6072'),('EXIT','ABC1234'),
                                          ('ENTRY','?'),('BAD','ABC1234')])
def test_invalid_rollback(ctl,direction,plate):
    before=ctl.status()
    with pytest.raises(ValueError):
        ctl.sim_auto(direction,plate)
    assert ctl.status()==before

def test_rapid_double_click(ctl):
    def attempt(_):
        try:
            return ctl.sim_auto('ENTRY','CSP2195')['recorded']
        except ValueError:
            return False
    with ThreadPoolExecutor(max_workers=4) as ex:
        assert sum(ex.map(attempt,range(4)))==1
    assert len(ctl.records())==1
    assert ctl.status()['available']==3

@pytest.mark.parametrize('opened',[False, True])
def test_cancel_then_reverse(ctl,opened):
    ctl.sim_auto('ENTRY','CSP2195')
    ctl.sim_sensor('A',True)
    ctl.authorize('ABC1234')
    if opened:
        ctl.gate_action('OPEN')
    ctl.sim_sensor('A',False)
    clean(ctl.status())
    ctl.sim_sensor('B',True)
    assert ctl.status()['direction']=='EXIT'
    ctl.authorize('CSP2195')
    ctl.gate_action('OPEN')
    ctl.complete_sim_passage()
    clean(ctl.status())
    assert ctl.status()['available']==4

@pytest.mark.parametrize('opened',[False,True])
def test_bad_recheck(ctl,opened):
    ctl.sim_sensor('A',True)
    ctl.authorize('ABC1234')
    if opened:
        ctl.gate_action('OPEN')
    with pytest.raises(ValueError,match='白名單'):
        ctl.authorize('AZR6072')
    assert not ctl.status()['permit_plate']
    with pytest.raises(ValueError):
        ctl.complete_sim_passage()
    ctl.sim_sensor('A',False)
    clean(ctl.status())
    assert not ctl.records()

def test_manual_occupancy_and_move(ctl):
    ctl.sim_sensor('P1',True)
    assert ctl.sim_auto('ENTRY','AMH8306')['spot']=='P2'
    ctl.sim_sensor('P2',False)
    ctl.sim_sensor('P4',True)
    assert ctl.status()['sim_parked']=={'AMH-8306':'P4'}
    assert ctl.sim_auto('EXIT','AMH8306')['spot']=='P4'
    assert ctl.status()['sensors']['P1'] and ctl.status()['available']==3
    ctl.reset_sim()
    assert ctl.status()['available']==4

def test_manual_no_interleaving(ctl):
    ctl.sim_sensor('A',True)
    with pytest.raises(ValueError):
        ctl.sim_auto('ENTRY','ABC1234')
    ctl.authorize('ABC1234')
    ctl.gate_action('OPEN')
    ctl.sim_sensor('B',True)
    ctl.sim_sensor('A',False)
    ctl.sim_sensor('B',False)
    clean(ctl.status())
    ctl.reset_sim()
    assert ctl.status()['sim_parked']=={'ABC-1234':'P1'}
    ctl.mode('HARDWARE')
    assert not any(ctl.status()['sensors'].values())
    with pytest.raises(ValueError):
        ctl.sim_auto('EXIT','ABC1234')
    assert 'sim_parked' not in ctl.status()
    with ctl.Session.begin() as db:
        assert db.query(DeviceCommand).count()==0
        db.get(SystemState,1).gate='CLOSED'
    ctl.mode('SIM')
    assert ctl.status()['sensors']['P1']

def test_site_isolation(tmp_path):
    site=create_app(dict(TESTING=True,PUBLIC_CONSOLE=True,APP_ENV='development',
                         DATABASE_URL='sqlite:///'+(tmp_path/'site.db').as_posix()))
    primary=site.extensions['parking_controller']
    primary.mode('HARDWARE')
    sim=mount_sim(site,'sqlite:///'+(tmp_path/'other.db').as_posix())
    c=site.test_client()
    page=c.get('/sim/')
    assert b'/sim/static/app.js' in page.data
    assert '切回 HARDWARE' in page.get_data(as_text=True)
    assert b'id="backHardware" class="btn primary" href="/"' in page.data
    assert c.get('/api/status').status_code==401
    assert c.get('/sim/api/status').json['mode']=='SIM'
    assert c.post('/sim/api/sim/auto',json={}).status_code==403
    import re
    headers={'X-CSRF-Token':re.search(rb'name="csrf-token" content="([^"]+)"',page.data).group(1).decode()}
    def post(path,**data):
        return c.post('/sim/api/'+path,json=data,headers=headers)
    before=primary.status()
    assert post('sim/auto',plate='AMH8306',direction='ENTRY').json['spot']=='P1'
    assert c.get('/sim/api/public/status').json['available']==3
    for path in ('mode','device/state','camera/recognize','usb/control','usb/sync','usb/screen'):
        assert post(path,mode='HARDWARE').status_code==403
    assert post('records/clear',confirm='DELETE_ALL',mode='SIM').json['count']==1
    assert c.get('/sim/api/status').json['available']==4
    assert primary.status()==before
    primary.engine.dispose()
    sim.extensions['parking_controller'].engine.dispose()



def test_full_after_permission_revokes(ctl):
    ctl.sim_sensor('A',True)
    ctl.authorize('AMH8306')
    for key in ('P1','P2','P3','P4'):
        ctl.sim_sensor(key,True)
    assert ctl.status()['permit_plate'] is None
    with pytest.raises(ValueError):
        ctl.gate_action('OPEN')
    ctl.sim_sensor('A',False)
    clean(ctl.status())

def test_legacy_active_without_spot(tmp_path):
    url='sqlite:///'+(tmp_path/'legacy.db').as_posix()
    c=ParkingController(url)
    with c.Session.begin() as db:
        db.add(Visit(plate='ABC-1234'))
    c.engine.dispose()
    c=ParkingController(url)
    assert c.status()['sim_parked']=={'ABC-1234':'P1'}
    c.sim_auto('EXIT','ABC-1234')
    assert c.status()['available']==4
    c.engine.dispose()


@pytest.mark.parametrize('first', ['A','B'])
@pytest.mark.parametrize('stage', ['waiting','authorized','open','crossing','partial','alert'])
def test_cancel_preserves_visits_and_sensors(ctl,first,stage):
    ctl.sim_auto('ENTRY','AMH8306')
    ctl.sim_sensor('P4',True)
    before=ctl.status()
    second='B' if first=='A' else 'A'
    ctl.sim_sensor(first,True)
    if stage not in ('waiting','alert'):
        ctl.authorize('ABC1234' if first=='A' else 'AMH8306')
    if stage in ('open','crossing','partial'):
        ctl.gate_action('OPEN')
    if stage in ('alert','crossing','partial'):
        ctl.sim_sensor(second,True)
    if stage=='partial':
        ctl.sim_sensor(first,False)
    token=ctl.status()['sim_passage']
    ctl.cancel_sim_passage(token)
    after=ctl.status()
    clean(after)
    assert not after['alert'] and not after['sim_passage']
    assert after['sensors']==before['sensors']
    assert after['sim_parked']==before['sim_parked']
    assert len(ctl.records())==1 and not ctl.records()[0]['left_at']
    ctl.sim_sensor(second,True)
    with pytest.raises(ValueError,match='已變更'):
        ctl.cancel_sim_passage(token)
    assert ctl.status()['sensors'][second]

def test_cancel_endpoint_and_hardware_guard(tmp_path):
    app=create_app(dict(TESTING=True,APP_ENV='development',PUBLIC_CONSOLE=True,
                        DATABASE_URL='sqlite:///'+(tmp_path/'cancel.db').as_posix()))
    c=app.test_client()
    ctl=app.extensions['parking_controller']
    c.get('/')
    with c.session_transaction() as sess:
        h={'X-CSRF-Token':sess['csrf']}
    ctl.sim_sensor('A',True)
    data={'passage':c.get('/api/status').json['sim_passage']}
    assert c.post('/api/sim/cancel',json=data).status_code==403
    assert c.post('/api/sim/cancel',json=data,headers=h).status_code==200
    assert c.post('/api/sim/cancel',json=data,headers=h).status_code==400
    ctl.mode('HARDWARE')
    before=ctl.status()
    assert c.post('/api/sim/cancel',json=data,headers=h).status_code==400
    assert ctl.status()==before
    with ctl.Session() as db:
        assert db.query(DeviceCommand).count()==0
    ctl.engine.dispose()
