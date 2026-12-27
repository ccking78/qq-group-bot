"""Bounded group policy; QQ event parsing and transport belong to NoneBot."""
import asyncio
import hashlib
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from nonebot.adapters.qq import GroupAtMessageCreateEvent

def digest(*values):
    return hashlib.sha256('\0'.join(values).encode()).hexdigest()

class Journal:
    def __init__(self,path,clock=time.time):
        self.path,self.clock=Path(path),clock
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY, digest TEXT NOT NULL, room TEXT NOT NULL, member TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL, status TEXT NOT NULL)')
            db.execute("UPDATE events SET status='failed' WHERE status='generating'")
            db.execute("UPDATE events SET status='uncertain' WHERE status='dispatching'")
        self.cleanup()
    def connect(self):
        from contextlib import contextmanager
        @contextmanager
        def connection():
            db=sqlite3.connect(self.path,timeout=3)
            db.execute('PRAGMA secure_delete=ON')
            try:
                with db:yield db
            finally:db.close()
        return connection()
    def cleanup(self):
        with self.connect() as db:db.execute("DELETE FROM events WHERE expires<=? AND status NOT IN ('uncertain','dispatching')",(self.clock(),))
    def uncertain(self):
        with self.connect() as db:return bool(db.execute("SELECT 1 FROM events WHERE status='uncertain' LIMIT 1").fetchone())
    def claim(self,key,body,room,member):
        self.cleanup();now=self.clock()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            old=db.execute('SELECT digest FROM events WHERE id=?',(key,)).fetchone()
            if old:return 'duplicate' if old[0]==body else 'identity_conflict'
            if db.execute('SELECT count(*) FROM events').fetchone()[0]>=50000:return 'journal_full'
            if db.execute('SELECT 1 FROM events WHERE member=? AND created>?',(member,now-10)).fetchone():return 'member_rate_limit'
            if db.execute('SELECT count(*) FROM events WHERE room=? AND created>?',(room,now-3600)).fetchone()[0]>=60:return 'group_rate_limit'
            db.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?)',(key,body,room,member,now,now+30*86400,'generating'))
        return None
    def mark(self,key,status):
        with self.connect() as db:
            if db.execute('UPDATE events SET status=? WHERE id=?',(status,key)).rowcount!=1:raise RuntimeError('missing_event')

class GroupChat:
    def __init__(self,app_id,groups,journal,answer,clock=time.time):
        if not app_id or not groups or len(groups)>5 or any(not isinstance(group,str) or not 1<=len(group)<=200 for group in groups):raise ValueError('explicit_groups_required')
        self.app_id,self.groups,self.journal,self.answer,self.clock=app_id,frozenset(groups),journal,answer,clock
        self.active=False;self.busy=False;self.epoch=0;self.context={}
    def activate(self):
        if self.journal.uncertain():return False
        self.epoch+=1;self.started=self.clock();self.active=True;return True
    def pause(self):
        self.active=False;self.epoch+=1;self.context.clear()
    def rejection(self,bot,event):
        if not self.active:return 'paused'
        if str(bot.self_id)!=self.app_id:return 'other_app'
        if not isinstance(event,GroupAtMessageCreateEvent) or not event.is_tome():return 'not_group_at'
        if event.group_openid not in self.groups:return 'other_group'
        if event.author.bot or not event.author.member_openid or not event.id:return 'invalid_sender'
        if event.attachments or event.msg_elements or event.reply or event.message_type not in (None,0):return 'non_plain_text'
        if any(segment.type!='text' for segment in event.get_message()):return 'non_plain_text'
        text=event.get_plaintext().strip()
        if not text or len(text)>2000:return 'invalid_text'
        try:
            timestamp=datetime.fromisoformat(event.timestamp.replace('Z','+00:00'))
            if timestamp.tzinfo is None:return 'invalid_time'
            at=timestamp.timestamp()
        except (ValueError,OverflowError):return 'invalid_time'
        if at<self.started or at>self.clock()+5 or self.clock()-at>120:return 'stale'
        return None
    async def handle(self,bot,event):
        reason=self.rejection(bot,event)
        if reason:return {'status':'ignored','reason':reason}
        if self.busy:return {'status':'ignored','reason':'busy'}
        text=event.get_plaintext().strip()
        room=digest(self.app_id,event.group_openid);member=digest(room,event.author.member_openid);key=digest(room,event.id)
        reason=self.journal.claim(key,digest(text),room,member)
        if reason:return {'status':'ignored','reason':reason}
        self.busy=True;epoch=self.epoch;dispatching=False
        now=self.clock()
        self.context={key:turns for key,turns in self.context.items() if turns and now-turns[-1][0]<900}
        turns=[turn for turn in self.context.get(member,[]) if now-turn[0]<900][-3:]
        try:
            result=await asyncio.wait_for(self.answer(text,[(turn[1],turn[2]) for turn in turns]),70)
            if self.rejection(bot,event) or not self.active or self.epoch!=epoch:
                self.journal.mark(key,'canceled');return {'status':'canceled'}
            if not isinstance(result,str) or not result.strip() or len(result)>900 or '<@' in result or '@所有人' in result or '@全体成员' in result:raise ValueError('invalid_answer')
            self.journal.mark(key,'dispatching');dispatching=True
            # Exact group + original msg ID, plain text only. One business submission.
            await asyncio.wait_for(bot.post_group_messages(group_openid=event.group_openid,msg_type=0,content=result,msg_id=event.id,msg_seq=1),15)
            self.journal.mark(key,'submitted')
            if self.active and self.epoch==epoch:
                self.context[member]=[*turns,(self.clock(),text,result)][-3:]
            return {'status':'submitted'}
        except asyncio.CancelledError:
            if dispatching:self.pause()
            self.journal.mark(key,'uncertain' if dispatching else 'canceled')
            raise
        except Exception:
            if dispatching:self.pause()
            self.journal.mark(key,'uncertain' if dispatching else 'failed')
            return {'status':'uncertain' if dispatching else 'failed'}
        finally:self.busy=False
