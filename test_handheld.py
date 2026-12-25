from usb_live import Live
from test_duplex import Virtual
import pytest
import time

@pytest.mark.parametrize('case',['allow','disabled','stale','expired','camera','wrong','offline','repeat'])
def test_scan(case):
    board=Virtual()
    log=[]
    board.write=lambda packet: log.append(packet) or len(packet)
    class Camera:
        def ready(self):return case!='camera'
    live=Live(board,None,':memory:',None,Camera())
    live.plate=live.sent_plate='AMH8306'
    live.sent_ticket=live.ocr_ticket=live.ride='b'*20
    live.status=('WAIT','-',live.ride,'4','0000','1','0','0')
    live.last=time.monotonic()
    live.target=live.sent_version=live.version='a'*24
    if case=='expired':live.sent_ticket='c'*20
    if case=='wrong':live.sent_plate='AVN3851'
    if case=='offline':live.last=0
    if case=='repeat':live.armed=True
    live.apply(dict(accepted=True,plates={'AMH8306':dict(enabled=case!='disabled')},version=live.version,duplicate=False,ride=live.ride,plate=live.plate),3 if case=='stale' else .1)
    assert log==([('#ZP1 AUTH '+'b'*20+' AMH8306\r\n').encode()] if case=='allow' else [])
    live.db.close()

@pytest.mark.parametrize('case',['local','server','unknown','unrelated','matched','unsent'])
def test_reentry(case,tmp_path):
    import json
    log=[]
    board=Virtual()
    board.write=lambda packet: log.append(packet) or len(packet)
    class Camera:
        def ready(self):return True
    f=tmp_path/'journal.db'
    db=Live(board,None,f,None,Camera()).db
    event=dict(key='e'*20,plate='AMH8306',direction='IN',test=False)
    if case not in ('server','unknown'):
        db.execute('INSERT INTO journal VALUES(?,?,?)',(event['key'],json.dumps(event),int(case!='unsent')))
        db.commit()
    db.close()
    live=Live(board,None,f,None,Camera())
    live.plate=live.sent_plate='AMH8306'
    live.sent_ticket=live.ocr_ticket=live.ride='b'*20
    live.status=('WAIT','-',live.ride,'4','0000','1','0','0')
    live.last=time.monotonic()
    live.target=live_sent=live.sent_version=live.version='a'*24
    response=dict(accepted=True,plates={'AMH8306':dict(enabled=True)},version=live_sent,ride=live.ride,plate=live.plate,duplicate=(case=='server'))
    if case=='unknown':del response['duplicate']
    if case in ('matched','unrelated'):response['pairs']={'f'*20:event['key'] if case=='matched' else 'c'*20}
    live.apply(response,.2)
    assert bool(log)==(case=='matched')
    if case not in ('matched','unknown'):assert live.feedback=='重複進入，不能進入'
    live.db.close()
