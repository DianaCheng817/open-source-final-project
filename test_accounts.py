"""Run with python -m unittest test_accounts. Uses an isolated local database."""
import contextlib
import http.cookiejar
import io
import json
import os
import secrets
import tempfile
import threading
import unittest
import urllib.request
import urllib.error
from unittest.mock import patch


class TestAccounts(unittest.TestCase):
    def test_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'HENGTU_HOME':tmp}):
            import importlib.util
            from pathlib import Path
            spec=importlib.util.spec_from_file_location('isolated',Path(__file__).with_name('server.py'))
            s=importlib.util.module_from_spec(spec)
            with contextlib.redirect_stdout(io.StringIO()):
                spec.loader.exec_module(s)
            self.assertEqual(s.state['runs'][0]['draft']['recoverable_amount'],318)
            s.Handler.log_message=lambda *args: None
            with s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler) as http:
                s.url='http://127.0.0.1:'+str(http.server_port)
                threading.Thread(target=http.serve_forever,daemon=True).start()
                try:
                    self.exercise(s)
                finally:
                    http.shutdown()

    def exercise(self,s):
        def client():
            op=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
            def call(path,status=200,**fields):
                req=urllib.request.Request(s.url+'/'+path,json.dumps(fields).encode(),
                                           {'Content-Type':'application/json','Origin':s.url})
                try:
                    with op.open(req,timeout=8) as response:
                        self.assertEqual(response.status,status)
                        return json.load(response)
                except urllib.error.HTTPError as err:
                    err.close()
                    self.assertEqual(err.code,status)
            return call
        admin,staff,boss=client(),client(),client()
        pw=secrets.token_urlsafe()
        data=admin('login',user='admin',pw=s.initial)
        self.assertNotIn('pw',data['me'])
        for user,role,agent in [('clerk','finance',staff),('boss','manager',boss)]:
            agent('register',name=user,user=user,pw=pw,role='admin')
            agent('login',403,user=user,pw=pw)
            agent('state',401)
            admin('manage',target=user,action='approve',role=role)
            self.assertEqual(agent('login',user=user,pw=pw)['me']['role'],role)
            agent('users',403)
            agent('manage',403,target=user,action='role',role='manager')
        r=data['runs'][0]
        d=dict(id=r['id'],action='approved',note='ok')
        staff('decision',403,**d)
        boss('decision',400,**d)
        for i in range(len(r['queue'])):
            staff('review',id=r['id'],index=i,note='verified')
        boss('decision',**d)
        staff('review',400,id=r['id'],index=0,note='')
        admin('decision',id=r['id'],action='returned',note='check')
        code=admin('manage',target='clerk',action='reset')['code']
        new=secrets.token_urlsafe()
        staff('reset',user='clerk',code=code,pw=new)
        staff('state',401)
        staff('reset',400,user='clerk',code=code,pw=new)
        staff('login',user='clerk',pw=new)
        staff('password',old=new,new=pw)
        admin('manage',target='clerk',action='disable')
        staff('state',401)
        staff('login',403,user='clerk',pw=pw)
        admin('manage',target='clerk',action='enable',role='finance')
        staff('login',user='clerk',pw=pw)
        staff('logout')
        staff('state',401)
        staff('register',name='pending',user='pending',pw=pw)
        admin('manage',target='pending',action='reject')
        staff('login',403,user='pending',pw=pw)
        admin('manage',target='boss',action='role',role='finance')
        boss('state',401)
        admin('manage',400,target='admin',action='disable')
