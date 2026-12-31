import sys,os,json,csv,io,time,secrets,hashlib,hmac,threading,webbrowser
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from http.cookies import SimpleCookie
root=Path(__file__).resolve().parent
sys.path.insert(0,str(root))
from main import Orchestrator,IntakeAgent,PriceCheckAgent,MeasurementAgent,DuplicateAgent,MergeAgent,validate_all
port=18761
url=f'http://127.0.0.1:{port}'
keys=['carrier_bill','waybill_ledger','price_book']
lock=threading.Lock()
sessions={}
db=Path(os.environ.get('HENGTU_HOME', str(root/'out'/'hengtu-local')))/'local.json'
if not os.environ.get('HENGTU_HOME') and (root/'local.json').exists() and not db.exists():
    db=root/'local.json'
db.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
def save():
    tmp=db.with_suffix('.tmp')
    tmp.write_text(json.dumps(state,ensure_ascii=False,allow_nan=False),encoding='utf8')
    os.replace(tmp,db)
def compute(files,name):
    if validate_all(): raise ValueError('任务契约未通过检查')
    data={}
    for key in keys:
        sample=(root/'data'/(key+'.csv')).read_text(encoding='utf-8-sig')
        txt=files[key].lstrip('\ufeff') if files else sample
        rows=list(csv.DictReader(io.StringIO(txt,newline='')))
        if not rows or len(rows)>3000 or any(None in r or None in r.values() for r in rows) or set(rows[0])!=set(sample.splitlines()[0].split(',')):
            raise ValueError(key+'.csv 列名或行格式不符，请使用模板，每张表 1 至 3000 行。')
        data[key]=rows
    r=Orchestrator(dict(intake=IntakeAgent(),price_check=PriceCheckAgent(),measurement=MeasurementAgent(),duplicate=DuplicateAgent(),merge=MergeAgent())).run(dict(data,batch_id=name,documents=[]))
    if r.status!='DONE' or any(x.status!='OK' for x in r.graph.steps): raise ValueError('核对未全部成功，请检查日期、金额、计费规则以及表格格式。原批次已保留。')
    return dict(id=secrets.token_hex(6),name=name,at=time.strftime('%Y-%m-%d %H:%M'),count=len(data['carrier_bill']),draft=r.draft,queue=r.human_queue,steps=json.loads(r.graph.to_json())['steps'],guards=[x.reason for x in r.guardrail.log],reviews={})
def derive(p,s):
    return hashlib.pbkdf2_hmac('sha256',p.encode(),bytes.fromhex(s),220000).hex()
import re

def now():
    return time.strftime('%Y-%m-%d %H:%M')

def credentials(pw):
    if not isinstance(pw, str) or not 8 <= len(pw) <= 128 or not pw.strip():
        raise ValueError('密码需为 8 至 128 位，不能全为空格')
    salt = secrets.token_hex(16)
    return {'salt':salt, 'pw':derive(pw,salt)}

def matches(person, pw):
    return isinstance(pw,str) and len(pw)<=128 and hmac.compare_digest(person['pw'],derive(pw,person['salt']))

def invalidate(user):
    for t,(owner,_) in list(sessions.items()):
        if owner==user:
            del sessions[t]
    resets.pop(user,None)

resets={}
if db.exists():
    state=json.loads(db.read_text(encoding='utf8'))
else:
    initial=secrets.token_urlsafe(12)
    state=dict(**credentials(initial),runs=[compute({},'2026 年 12 月 · 示例月结')])
    print('First login: admin   Password:',initial,flush=True)
if 'users' not in state:
    state['users']={'admin':dict(role='admin',status='active',name='管理员',
                                 salt=state.pop('salt'),pw=state.pop('pw'),at=now())}
    save()
users=state['users']

def public(user):
    person=users[user]
    return dict(user=user,**{k:person[k] for k in ('name','role','status','at')})

def dashboard(user):
    return dict(me=public(user),runs=state['runs'])

def account_action(d,operator):
    target=d['target']
    person=users.get(target)
    if not person or target=='admin':
        raise ValueError('不可操作该账号')
    action=d['action']
    current=person['status']
    if action=='reset' and current=='active':
        code=secrets.token_urlsafe(15)
        resets[target]=(code,time.time()+900)
        return {'code':code}
    if (action,current) in [('approve','pending'),('enable','disabled'),('role','active'),('approve','rejected')]:
        if d.get('role') not in ('finance','manager'):
            raise ValueError('请指定财务人员或财务主管')
        person.update(status='active',role=d['role'])
    elif action=='reject' and current=='pending':
        person.update(status='rejected')
    elif action=='disable' and current=='active':
        person.update(status='disabled')
    else:
        raise ValueError('账号状态已变化，请刷新')
    invalidate(target)
    person.update(changedBy=operator,changedAt=now())
    save()
    return {'users':[public(k) for k in users]}


class Handler(BaseHTTPRequestHandler):
    def reply(self,x,status=200,mime='application/json; charset=utf-8',cookie=None):
        if not isinstance(x,bytes):x=json.dumps(x,ensure_ascii=False,allow_nan=False).encode()
        self.send_response(status)
        for k,v in [('Content-Type',mime),('Content-Length',str(len(x))),('Cache-Control','no-store'),('X-Frame-Options','DENY'),('X-Content-Type-Options','nosniff'),('Content-Security-Policy',"default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")]: self.send_header(k,v)
        if cookie is not None:self.send_header('Set-Cookie',f'htsession={cookie}; Path=/; HttpOnly; SameSite=Strict; Max-Age={28800 if cookie else 0}')
        self.end_headers();self.wfile.write(x)
    def do_GET(self):
        if self.headers.get('Host')!=url[7:]:return self.reply({},403)
        name=self.path.split('?')[0][1:] or 'index.html'
        types={'index.html':'text/html; charset=utf-8','road.jpg':'image/jpeg','app.js':'text/javascript; charset=utf-8','style.css':'text/css; charset=utf-8',**{'data/'+k+'.csv':'text/csv; charset=utf-8' for k in keys}}
        if name not in types:return self.reply({},404)
        self.reply((root/name).read_bytes(),mime=types[name])
    def do_POST(self):
        if self.headers.get('Origin')!=url or self.headers.get('Host')!=url[7:] or self.headers.get_content_type()!='application/json':return self.reply({},403)
        try:
            n=int(self.headers.get('Content-Length',0))
            if not 0<n<=4000000:raise ValueError('文件总大小超过限制')
            d=json.loads(self.rfile.read(n))
            token=SimpleCookie(self.headers.get('Cookie','')).get('htsession')
            token=token.value if token else ''
            with lock:
                user=d.get('user','').strip().lower()
                if self.path=='/register':
                    name=d.get('name','').strip()
                    if not re.fullmatch(r'[a-z0-9_]{3,24}',user) or not 1<=len(name)<=24:
                        raise ValueError('请填写姓名，账号限 3 至 24 位字母、数字或下划线')
                    if user in users:
                        raise ValueError('此账号已存在，请登录或联系管理员')
                    users[user]=dict(name=name,role='finance',status='pending',at=now(),**credentials(d['pw']))
                    save()
                    return self.reply({})
                if self.path=='/reset':
                    key,until=resets.get(user,('',0))
                    if until<=time.time() or not hmac.compare_digest(key.encode(),d['code'].strip().encode()):
                        raise ValueError('重置码无效或已过期，请联系管理员')
                    users[user].update(credentials(d['pw']))
                    invalidate(user)
                    save()
                    return self.reply({})
                if self.path=='/login':
                    person=users.get(user)
                    if not person or not matches(person,d['pw']):
                        return self.reply({'error':'账号或密码不正确'},401)
                    if person['status']!='active':
                        return self.reply({'error':{'pending':'注册申请待管理员审批','rejected':'申请已被拒绝，请联系管理员','disabled':'账号已停用，请联系管理员'}[person['status']]},403)
                    sessions.pop(token,None)
                    token=secrets.token_urlsafe(32)
                    sessions[token]=(user,time.time()+28800)
                    return self.reply(dashboard(user),cookie=token)
                user,expires=sessions.get(token,('',0))
                if expires<=time.time() or users[user]['status']!='active':
                    return self.reply({'error':'请重新登录'},401,cookie='')
                person=users[user]
                if self.path=='/logout':
                    sessions.pop(token,None)
                    return self.reply({},cookie='')
                if self.path in ('/users','/manage'):
                    if person['role']!='admin':
                        return self.reply({'error':'仅管理员可管理用户'},403)
                    if self.path=='/users':
                        return self.reply({'users':[public(k) for k in users]})
                    return self.reply(account_action(d,user))
                if self.path=='/password':
                    if not matches(person,d['old']):
                        raise ValueError('当前密码不正确')
                    person.update(credentials(d['new']))
                    invalidate(user)
                    sessions[token]=(user,expires)
                    save()
                elif self.path=='/run':
                    r=compute(d['files'],d['name'].strip()[:48] or '月度对账')
                    json.dumps(r,allow_nan=False)
                    r['creator']=user
                    state['runs'].insert(0,r)
                    save()
                elif self.path in ('/review','/decision'):
                    r=next(x for x in state['runs'] if x['id']==d['id'])
                    decision=r.get('decision',{}).get('status')
                    if self.path=='/review':
                        if decision=='approved':
                            raise ValueError('已审核通过，请先由主管或管理员重新打开')
                        k=int(d['index'])
                        if not 0<=k<len(r['queue']):
                            raise ValueError('记录不存在')
                        if d['note'].strip():
                            r['reviews'][str(k)]={'note':d['note'].strip()[:500],'date':now(),'user':user}
                        else:
                            r['reviews'].pop(str(k),None)
                    else:
                        if person['role'] not in ('admin','manager'):
                            return self.reply({'error':'仅财务主管或管理员可审核结算建议'},403)
                        action=d['action']
                        note=d['note'].strip()
                        if action not in ('approved','returned') or not 1<=len(note)<=500:
                            raise ValueError('请选择审核结论并填写理由')
                        if action=='approved' and (decision=='approved' or len(r['reviews'])!=len(r['queue'])):
                            raise ValueError('请先完成全部复核，已通过的批次不能重复审批')
                        r['decision']=dict(user=user,status=action,note=note,date=now())
                        r.setdefault('history',[]).append(r['decision'])
                    save()
                elif self.path!='/state':
                    return self.reply({},404)
                return self.reply(dashboard(user))
        except ValueError as exc:
            self.reply({'error':str(exc) if type(exc)==ValueError else '数据格式错误'},400)
        except Exception:
            self.reply({'error':'请求未完成，请检查输入或本地存储'},400)

if __name__=='__main__':
    try:srv=ThreadingHTTPServer(('127.0.0.1',port),Handler)
    except OSError:
        print('Port 18761 already in use.');sys.exit(1)
    if '--recover-admin' in sys.argv:
        code=secrets.token_urlsafe(15)
        resets['admin']=(code,time.time()+900)
        print('One-time admin reset code (15 minutes):',code,flush=True)
    print(url,flush=True)
    if '--open' in sys.argv:threading.Timer(.5,lambda:webbrowser.open(url)).start()
    srv.serve_forever()
