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
if db.exists():state=json.loads(db.read_text(encoding='utf8'))
else:
    salt=secrets.token_hex(16)
    initial=secrets.token_urlsafe(12)
    print('First login: admin   Password:',initial,flush=True)
    state=dict(salt=salt,pw=derive(initial,salt),runs=[compute({},'2026 年 12 月 · 示例月结')])
    save()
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
                if self.path=='/login':
                    if d.get('user')!='admin' or not hmac.compare_digest(state['pw'],derive(d['pw'],state['salt'])):return self.reply({'error':'账号或密码不正确'},401)
                    sessions.pop(token,None);token=secrets.token_urlsafe(32);sessions[token]=time.time()+28800
                    return self.reply(state['runs'],cookie=token)
                if sessions.get(token,0)<time.time():return self.reply({'error':'请重新登录'},401)
                if self.path=='/logout':
                    sessions.pop(token,None);return self.reply({},cookie='')
                if self.path=='/run':
                    r=compute(d['files'],d['name'].strip()[:48] or '月度对账')
                    json.dumps(r,allow_nan=False)
                    state['runs'].insert(0,r);save()
                elif self.path=='/review':
                    r=next(x for x in state['runs'] if x['id']==d['id'])
                    k=int(d['index'])
                    if not 0<=k<len(r['queue']): raise ValueError('记录不存在')
                    if d['note'].strip():r['reviews'][str(k)]={'note':d['note'].strip()[:500],'date':time.strftime('%Y-%m-%d %H:%M')}
                    else:r['reviews'].pop(str(k),None)
                    save()
                elif self.path=='/password':
                    if not hmac.compare_digest(state['pw'],derive(d['old'],state['salt'])) or len(d['new'])<8:raise ValueError('当前密码不正确，或新密码不足 8 位')
                    state['pw']=derive(d['new'],state['salt']);save();sessions.clear();sessions[token]=time.time()+28800
                elif self.path!='/state':return self.reply({},404)
                self.reply(state['runs'])
        except Exception as e:self.reply({'error':str(e) if type(e)==ValueError else '数据格式异常，请使用 UTF-8 编码的 CSV 模板。'},400)
if __name__=='__main__':
    try:srv=ThreadingHTTPServer(('127.0.0.1',port),Handler)
    except OSError:
        print('Port 18761 already in use.');sys.exit(1)
    print(url,flush=True)
    if '--open' in sys.argv:threading.Timer(.5,lambda:webbrowser.open(url)).start()
    srv.serve_forever()
