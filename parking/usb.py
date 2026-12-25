"""USB adapter for the single-lane model. Commands expire and belong to one crossing."""
import re
import secrets
from datetime import datetime
from sqlalchemy import Column, Integer, JSON, String, select
from .models import Visit, Base, SystemState, utcnow
from .core import DEFAULT_DEMO_PLATES, stamp

class Device(Base):
    __tablename__ = 'usb_config'
    id = Column(Integer, primary_key=True)
    plates = Column(JSON, default=dict)
    version = Column(String(40))
    current = Column(JSON, default=dict)
    command = Column(JSON, nullable=True)

class PendingClear(Base):
    __tablename__ = 'usb_pending_clear'
    id = Column(Integer, primary_key=True)
    data = Column(JSON)

class Crossing(Base):
    __tablename__ = 'usb_crossings'
    key = Column(String(48), primary_key=True)
    data = Column(JSON)

def check(ok, msg):
    if not ok:
        raise ValueError(msg)

def compact(v):
    check(isinstance(v,str) and re.fullmatch('[A-Z]{3}-?[0-9]{4}',v),'車牌須為三個英文字母及四碼數字')
    p=v.replace('-','')
    check(p[:3]+'-'+p[3:] not in DEFAULT_DEMO_PLATES and p!='MNX9378','示範或排除車牌不可用於實體')
    return p

def valid_key(v):
    return isinstance(v,str) and re.fullmatch('[a-f0-9]{20,40}',v)

def present(db, plate, test):
    if not plate:
        return False
    return any(x['direction']=='IN' and x['plate']==plate and x['test']==test
               and not x.get('paired')
               for x in db.scalars(select(Crossing.data)))

def dbrow(db):
    row=db.get(Device,1)
    if row is None:
        row=Device(id=1,plates={},current={})
        db.add(row)
        db.flush()
    return row

def fresh(st, row):
    return bool(st.mode=='HARDWARE' and row.current and st.device_last_seen and
                row.current.get('boot')==st.device_boot_id and
                (utcnow()-st.device_last_seen).total_seconds()<5)

def install(app,ctl,protect,device_protect,payload):
    from flask import jsonify
    # Keep simulation records and plates in the original tables.
    @app.get('/api/usb')
    @protect
    def overview():
        with ctl.lock,ctl.Session.begin() as db:
            st=db.get(SystemState,1)
            row=dbrow(db)
            v=row.current
            parked={}
            for spot,key in v.get('owners',{}).items():
                record=db.get(Crossing,key)
                if (record and st.sensors.get(spot) and record.data.get('spot')==spot
                        and record.data['direction']=='IN' and not record.data.get('paired')):
                    parked[spot]=record.data['plate']
            return jsonify(online=fresh(st,row),current=v,plates=row.plates,parked=parked,
                           duplicate=present(db,v.get('plate'),v.get('test')),
                           synced=bool(row.version and row.current.get('version')==row.version),
                           pending=bool(row.command and row.command['expires']>stamp(utcnow())))

    @app.post('/api/usb/screen')
    @protect
    def screen():
        enabled=payload().get('enabled')
        check(type(enabled) is bool,'請選擇開關狀態')
        with ctl.lock,ctl.Session.begin() as db:
            row=dbrow(db)
            check(fresh(db.get(SystemState,1),row) and row.current.get('screen'),'請先連接手持鏡頭程式')
            row.current=dict(row.current,display_request=dict(id=secrets.token_hex(12),enabled=enabled))
        return jsonify(ok=True)

    @app.post('/api/usb/plate')
    @protect
    def plate():
        d=payload()
        p=compact(str(d.get('plate','')).strip().upper())
        enabled=d.get('enabled')
        note=d.get('note','')
        check(type(enabled) is bool and isinstance(note,str) and len(note)<=120,'車牌欄位錯誤')
        with ctl.lock,ctl.Session.begin() as db:
            st=db.get(SystemState,1)
            row=dbrow(db)
            check(st.mode=='HARDWARE' and row.version,'等待實體名單初始化')
            check(p in row.plates or len(row.plates)<100,'實體名單已達 100 筆')
            items=dict(row.plates)
            items[p]=dict(enabled=enabled,note=note if enabled else items.get(p,{}).get('note',''))
            row.plates=items
            row.version=secrets.token_hex(12)
            row.command=None
            ctl.event(db,'PLATE',p+(' 已啟用' if enabled else ' 已停用'))
        return jsonify(ok=True)

    @app.post('/api/usb/control')
    @protect
    def control():
        d=payload()
        action=d.get('action')
        with ctl.lock,ctl.Session.begin() as db:
            st=db.get(SystemState,1)
            row=dbrow(db)
            v=row.current
            check(fresh(st,row),'裝置離線或資料過期')
            check(valid_key(v.get('ride')) and v['ride']==d.get('ride'),'通行請求已變更')
            check(not row.command or row.command['expires']<=stamp(utcnow()),'前一命令處理中')
            if action=='OPEN':
                p=compact(d.get('plate'))
                check(not present(db,p,v['test']),'重複進入，不能進入')
                check(v['phase']=='WAIT' and v['plate']==p and st.sensors['A'] and not st.sensors['B'],'入口或辨識結果不符')
                check(row.version and row.version==v['version'] and row.plates.get(p,{}).get('enabled'),'名單未同步或未獲授權')
                check(not all(st.sensors['P'+str(i)] for i in range(1,5)),'已滿位')
            elif action=='CLOSE':
                check(v['phase']=='OPEN' and v['passed'] and v['remote'] and not st.sensors['A'] and not st.sensors['B'],'須通過對側並清空車道')
            else:
                raise ValueError('命令錯誤')
            from datetime import timedelta
            row.command=dict(id=secrets.token_hex(10),action=action,ride=v['ride'],plate=v['plate'],
                             version=row.version,expires=stamp(utcnow()+timedelta(seconds=5)))
            ctl.event(db,'COMMAND','已請求'+('開閘' if action=='OPEN' else '關閘')+'，等待板端回報')
        return jsonify(ok=True)

    @app.get('/api/usb/history')
    @protect
    def history():
        with ctl.lock,ctl.Session() as db:
            rows=sorted((r.data for r in db.scalars(select(Crossing))),key=lambda r:r['at'],reverse=True)
            return jsonify(items=rows)

    @app.post('/api/records/clear')
    @protect
    def clear_records():
        d=payload()
        with ctl.lock,ctl.Session.begin() as db:
            st=db.get(SystemState,1)
            check(d.get('mode')==st.mode and d.get('confirm')=='DELETE_ALL','請確認目前模式與刪除操作')
            check(st.gate=='CLOSED' and not any(st.sensors.get(k) for k in ('A','B')),'請等車道清空並關閘')
            if st.mode=='HARDWARE':
                row=dbrow(db)
                check(fresh(st,row) and row.current.get('ready') and row.current['phase']=='CLOSED'
                      and not db.get(PendingClear,1),'請等電腦上線並完成同步')
                keys=list(db.scalars(select(Crossing.key)))
                if keys:
                    db.add(PendingClear(id=1,data=dict(id=secrets.token_hex(12),keys=keys)))
                count=db.query(Crossing).delete()
            else:
                check(st.mode=='SIM','無效模式')
                count=ctl.clear_sim_records(db,st)
            ctl.event(db,'RESET','管理員刪除進出紀錄 '+str(count)+' 筆')
        return jsonify(ok=True,count=count)

    @app.post('/api/usb/match')
    @protect
    def match():
        d=payload()
        with ctl.lock,ctl.Session.begin() as db:
            check(db.get(SystemState,1).mode=='HARDWARE','非實體模式')
            check(valid_key(d.get('entry')) and valid_key(d.get('exit')),'請選擇紀錄')
            a,b=db.get(Crossing,d['entry']),db.get(Crossing,d['exit'])
            check(a and b and a.data['direction']=='IN' and b.data['direction']=='OUT'
                  and not a.data.get('paired') and not b.data.get('paired')
                  and a.data['at']<=b.data['at'] and a.data['test']==b.data['test'],'無法配對這兩筆紀錄')
            a.data=dict(a.data,paired=b.key)
            b.data=dict(b.data,paired=a.key,plate=a.data['plate'])
            ctl.event(db,'MATCH','管理員確認離場 '+a.data['plate'])
        return jsonify(ok=True)

    @app.post('/api/usb/sync')
    @device_protect('DEVICE_TOKEN')
    def sync():
        d=payload()
        v=d.get('usb')
        sensors=d.get('sensors')
        check(isinstance(v,dict) and isinstance(sensors,dict) and set(sensors)=={'P1','P2','P3','P4','A','B'}
              and all(type(x) is bool for x in sensors.values()),'需六個感測器')
        check(v.get('phase') in ('INIT','CLOSED','WAIT','FULL','CONFLICT','CANCEL','EXPIRED','OPEN','CLOSING','HOLD')
              and v.get('direction') in ('-','IN','OUT') and all(type(v.get(k)) is bool for k in ('passed','test','remote'))
              and (v.get('ride')=='' or valid_key(v.get('ride'))) and (v.get('plate')=='' or
              (isinstance(v.get('plate'),str) and re.fullmatch('[A-Z]{3}[0-9]{4}',v['plate'])))
              and isinstance(v.get('version'),str),'USB 狀態錯誤')
        v={k:v[k] for k in ('phase','direction','passed','test','remote','ride','plate','version')}
        v['boot']=d.get('boot_id')
        v['ready']=d.get('ready') is True
        owners=d.get('owners',{})
        check(isinstance(owners,dict) and all(k in ('P1','P2','P3','P4') and valid_key(x)
              for k,x in owners.items()),'車位資料錯誤')
        v['owners']=owners
        screen=d.get('screen')
        if isinstance(screen,dict) and type(screen.get('visible')) is bool:
            v['screen']=dict(visible=screen['visible'],id=screen.get('id',''))
        with ctl.lock:
            accepted=ctl.device_state(d)
            check(accepted.get('accepted'),'過期封包')
            with ctl.Session.begin() as db:
                row=dbrow(db)
                restore=not row.version
                if restore:
                    seed=d.get('seed',{})
                    check(isinstance(seed,dict) and len(seed)<=100 and
                          all(compact(k)==k and isinstance(x,dict) and type(x.get('enabled')) is bool
                              and isinstance(x.get('note'),str) and len(x['note'])<=120 for k,x in seed.items()),'初始名單不合法')
                    check(seed or d.get('initialized') is True,'需由本機提供名單')
                    row.plates=seed
                    row.version=secrets.token_hex(12)
                if row.current.get('boot')!=v['boot']:
                    row.command=None
                previous=row.current
                request=previous.get('display_request')
                if request and previous.get('boot')==v['boot'] and screen and request['id']!=screen.get('id'):
                    v['display_request']=request
                row.current=v
                ack=d.get('ack')
                if isinstance(ack,dict) and ack.get('result') in ('OPEN','CLOSE','FAILED'):
                    if row.command and row.command['id']==ack.get('id'):
                        ctl.event(db,'USB','板端命令結果 '+ack['result'])
                        row.command=None
                event=d.get('crossing')
                pending=db.get(PendingClear,1)
                if pending and d.get('cleared')==pending.data['id']:
                    db.delete(pending)
                    pending=None
                if pending and isinstance(event,dict) and event.get('key') in pending.data['keys']:
                    event=None
                saved=None
                if event:
                    check(isinstance(event,dict) and valid_key(event.get('key')) and event.get('direction') in ('IN','OUT')
                          and type(event.get('test')) is bool and isinstance(event.get('at'),str),'通行紀錄錯誤')
                    datetime.strptime(event['at'],'%Y-%m-%dT%H:%M:%S.%fZ')
                    saved=event['key']
                    p=compact(event.get('plate')) if event['direction']=='IN' else ''
                    existing=db.get(Crossing,saved)
                    spot=event.get('spot')
                    check(spot in (None,'P1','P2','P3','P4'),'車格錯誤')
                    route=event.get('route',[spot] if spot else [])
                    check(isinstance(route,list) and len(route)<=100 and all(x in ('P1','P2','P3','P4') for x in route)
                          and (not route or route[-1]==spot),'車格路徑錯誤')
                    if existing and p and spot and existing.data['plate']==p and not existing.data.get('paired'):
                        before=existing.data.get('spot')
                        if before and before!=spot:
                            ctl.event(db,'MOVE',p+' 移車 '+before+' → '+spot)
                        existing.data=dict(existing.data,spot=spot,route=route)
                    if existing and not p and not existing.data.get('paired') and valid_key(event.get('paired')):
                        old=db.get(Crossing,event['paired'])
                        if (old and old.data['direction']=='IN' and existing.data['direction']=='OUT'
                                and old.data['test']==existing.data['test'] and old.data['at']<=existing.data['at']
                                and not old.data.get('paired')):
                            old.data=dict(old.data,paired=saved)
                            extra=dict(spot=spot,auto=True) if event.get('auto') and spot and old.data.get('spot')==spot else {}
                            existing.data=dict(existing.data,paired=old.key,plate=old.data['plate'],**extra)
                    if not existing:
                        data=dict(key=saved,at=event['at'],direction=event['direction'],test=event['test'],plate=p)
                        if p and spot:
                            data.update(spot=spot,route=route)
                        if not p and valid_key(event.get('paired')):
                            old=db.get(Crossing,event['paired'])
                            if (old and old.data['direction']=='IN' and old.data['test']==data['test']
                                    and old.data['at']<=data['at']
                                    and not old.data.get('paired')):
                                if event.get('auto') and spot and old.data.get('spot')==spot:
                                    data.update(auto=True,spot=spot)
                                old.data=dict(old.data,paired=saved)
                                data.update(paired=old.key,plate=old.data['plate'])
                        db.add(Crossing(key=saved,data=data))
                        if (utcnow()-datetime.strptime(event['at'],'%Y-%m-%dT%H:%M:%S.%fZ')).total_seconds()<30:
                            ctl.event(db,'PASS',('【測試】' if data['test'] else '')+(p+' 已進場' if p else data['plate']+' 已離場' if data['plate'] else '車輛已離場，待確認車牌'))
                db.flush()
                duplicate=present(db,v['plate'],v['test'])
                if duplicate and v['phase']=='WAIT' and (previous.get('ride'),previous.get('plate'))!=(v['ride'],v['plate']):
                    ctl.event(db,'ALERT',v['plate']+' 重複進入，不能進入')
                elif (v['phase']=='WAIT' and v['plate'] and not row.plates.get(v['plate'],{}).get('enabled')
                      and (previous.get('ride'),previous.get('plate'))!=(v['ride'],v['plate'])):
                    ctl.event(db,'ALERT',v['plate']+' 非白名單，禁止進入')
                pairs={x['key']:x['paired'] for x in db.scalars(select(Crossing.data))
                       if x['direction']=='OUT' and x.get('paired')}
                cmd=row.command
                if cmd and (cmd['expires']<=stamp(utcnow()) or cmd['ride']!=v['ride'] or
                            cmd['version']!=row.version or (cmd['action']=='OPEN' and
                            (duplicate or v['phase']!='WAIT' or cmd['plate']!=v['plate'] or not row.plates.get(v['plate'],{}).get('enabled')))):
                    row.command=None
                    cmd=None
                return jsonify(accepted=True,screen=v.get('display_request'),version=row.version,plates=row.plates,command=cmd,saved=saved,
                               clear=pending.data if pending else None,restore=restore,duplicate=duplicate,pairs=pairs,ride=v['ride'],plate=v['plate'])
