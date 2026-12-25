"""單車道模型。只接受穩定且唯一的車格變化。"""
import json

class Spots:
    def __init__(self, live):
        self.live = live
        row = live.db.execute("SELECT data FROM config WHERE k='owners'").fetchone()
        self.owners = json.loads(row[0]) if row else {}
        self.raw = self.stable = None
        self.waiting = {}
        self.left = {}
        self.block_until = 0

    def save(self):
        self.live.db.execute("INSERT OR REPLACE INTO config VALUES('owners',?)",
                             (json.dumps(self.owners),))

    def observe(self, bits, now):
        if bits != self.raw:
            self.raw, self.since = bits, now
        if self.stable is None:
            self.stable = bits
            self.owners = {s:k for s,k in self.owners.items() if bits[int(s[1])-1]=='1'}
            with self.live.db:
                self.save()
        if now-self.since < .7:
            return
        old, self.stable = self.stable, bits
        filled = []
        for i,(a,b) in enumerate(zip(old,bits),1):
            spot = 'P'+str(i)
            if a == b:
                continue
            if b == '0':
                self.left[spot] = (self.owners.pop(spot,None),now)
            elif spot in self.left:
                key,_ = self.left.pop(spot)
                if key:
                    self.owners[spot] = key
                if self.waiting:
                    self.block_until = now+120
            else:
                filled.append(spot)
        phase,direction = self.live.status[:2]
        if direction=='IN' and phase=='OPEN' and self.live.active and not self.live.done and self.live.ride not in self.owners.values():
            self.waiting.setdefault(self.live.ride,now)
        if any(now-t>120 for t in self.waiting.values()):
            self.waiting.clear()
        if len(self.waiting)>1:
            self.block_until=now+120
            self.waiting.clear()
        if filled:
            if self.left and not self.waiting:
                if (len(filled)==len(self.left)==1 and phase=='CLOSED'
                        and self.live.status[5:7]==('0','0') and now>=self.block_until):
                    owner,since=next(iter(self.left.values()))
                    if owner and now-since<=120 and owner not in self.live.pairs.values():
                        self.owners[filled[0]]=owner
                # Multiple simultaneous changes cannot identify an exit either.
                self.left.clear()
            elif len(filled)==len(self.waiting)==1 and now>=self.block_until and not self.left:
                k,t = next(iter(self.waiting.items()))
                if now-t<=120:
                    self.owners[filled[0]]=k
            elif self.waiting:
                self.left.clear()
                self.block_until=now+120
            self.waiting.clear()
        if old!=bits:
            with self.live.db:
                self.save()
                for spot in filled:
                    k=self.owners.get(spot)
                    if k:
                        row=self.live.db.execute('SELECT data FROM journal WHERE k=?',(k,)).fetchone()
                        if row:
                            event=json.loads(row[0])
                            route=event.get('route', [event['spot']] if event.get('spot') else [])
                            if not route or route[-1]!=spot:
                                route.append(spot)
                            event.update(spot=spot,route=route[-100:])
                            self.live.db.execute('UPDATE journal SET data=?,sent=0 WHERE k=?',(json.dumps(event),k))
                            self.live.nextpost=0
        if getattr(self,"last_phase",None)==phase:
            return
        self.last_phase=phase
        if phase in ('CLOSED','CANCEL','EXPIRED','INIT','FULL','CONFLICT'):
            for k in list(self.waiting)+list(self.owners.values()):
                if not self.live.db.execute('SELECT 1 FROM journal WHERE k=?',(k,)).fetchone():
                    self.waiting.pop(k,None)
                    self.owners={s:v for s,v in self.owners.items() if v!=k}

    def complete(self, event, now):
        k=event['key']
        if event['direction']=='IN':
            for s,owner in self.owners.items():
                if owner==k:
                    event.update(spot=s,route=[s])
                    return
            self.waiting.setdefault(k,now)
            if len(self.waiting)>1:
                self.block_until=now+120
                self.waiting.clear()
            return
        candidates,self.left=self.left,{}
        if len(candidates)!=1 or self.raw!=self.stable or self.live.status[4]!=self.stable:
            return
        spot,(owner,since)=next(iter(candidates.items()))
        if not owner or owner in self.live.pairs.values() or now-since>120:
            return
        row=self.live.db.execute('SELECT data FROM journal WHERE k=?',(owner,)).fetchone()
        if row:
            entry=json.loads(row[0])
            if entry['test']==event['test'] and entry.get('spot')==spot:
                event.update(spot=spot,paired=owner,plate=entry['plate'],auto=True)
                self.live.pairs[k]=owner
                self.live.db.execute("INSERT OR REPLACE INTO config VALUES('pairs',?)",
                                     (json.dumps(self.live.pairs),))
