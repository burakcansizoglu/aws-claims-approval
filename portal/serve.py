"""Local demo only. A single operator simulates two distinct Cognito subjects.
No tokens, passwords or AWS console sessions go to the browser or a file.
"""
import json, os, re, secrets, time, urllib.error, urllib.request, subprocess
from pathlib import Path
from http.server import BaseHTTPRequestHandler,HTTPServer
import boto3

HOST="127.0.0.1"
PORT=8391
ORIGIN=f"http://{HOST}:{PORT}"

class Staff:
    def __init__(self):
        cfg=json.loads(subprocess.check_output(['terraform','output','-json']))
        self.pool=cfg['auth']['value']
        self.endpoint=cfg['endpoint']['value']
        self.prefix=cfg['prefix']['value']
        if not re.fullmatch(r"nxwater[a-z0-9]{6,12}",self.prefix) or not re.fullmatch(
                r'https://[a-z0-9]+\.execute-api\.eu-west-1\.amazonaws\.com/action',self.endpoint):
            raise ValueError("Unexpected deployment")
        self.c=boto3.client('cognito-idp',region_name=self.pool['region'])
        if self.c.describe_user_pool(UserPoolId=self.pool['pool'])['UserPool']['Name']!=self.prefix+'-staff':
            raise ValueError("Select the lab user pool")
        self.tokens={}

    def token(self,role):
        if role not in ('analyst','manager'):
            raise ValueError("Unknown group")
        if role not in self.tokens or self.tokens[role][0]<time.time():
            password=secrets.token_urlsafe(27)+'7!Aa'
            self.c.admin_set_user_password(UserPoolId=self.pool['pool'],Username=role,Password=password,Permanent=True)
            result=self.c.admin_initiate_auth(UserPoolId=self.pool['pool'],ClientId=self.pool['client'],
                AuthFlow='ADMIN_USER_PASSWORD_AUTH',AuthParameters={'USERNAME':role,'PASSWORD':password})
            self.tokens[role]=(time.time()+720,result['AuthenticationResult']['IdToken'])
        return self.tokens[role][1]

    def request(self,role,action,claim_id=None,**extra):
        data={'action':action,**extra}
        if claim_id: data['claim_id']=claim_id
        req=urllib.request.Request(self.endpoint,json.dumps(data).encode(),{'Content-Type':'application/json'})
        if role:
            req.add_unredirected_header("Authorization","Bearer "+self.token(role))
        try:
            with urllib.request.urlopen(req,timeout=24) as res:
                return res.status,json.load(res)
        except urllib.error.HTTPError as error:
            return error.code,json.load(error)

class Handler(BaseHTTPRequestHandler):
    def send(self,code,content,mime="application/json"):
        self.send_response(code)
        self.send_header("Content-Type",mime)
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(content)
    def do_GET(self):
        if self.headers.get("Host")!=f"{HOST}:{PORT}" or self.path!='/':
            return self.send_error(404)
        self.send(200,Path(__file__).with_name('index.html').read_bytes(),"text/html; charset=utf-8")
    def do_POST(self):
        if (self.path!='/action' or self.headers.get('Host')!=f"{HOST}:{PORT}" or self.headers.get('Origin')!=ORIGIN
                or self.headers.get('X-Lab')!='claims' or self.headers.get('Content-Type')!='application/json'):
            return self.send_error(403)
        try:
            size=int(self.headers['Content-Length'])
            if not 0<size<2048:
                return self.send_error(413)
            data=json.loads(self.rfile.read(size))
            code,result=staff.request(**data)
            self.send(code,json.dumps(result).encode())
        except Exception as exc:
            print(type(exc).__name__,flush=True)
            self.send(502,b'{"error":"Upstream request failed."}')
    def log_message(self,*args): pass

if __name__=='__main__':
    staff=Staff()
    print(ORIGIN,flush=True)
    HTTPServer((HOST,PORT),Handler).serve_forever()
