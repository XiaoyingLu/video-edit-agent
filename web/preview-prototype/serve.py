# PROTOTYPE, throw away. Serves this folder on this computer only, with byte ranges so video can seek.
import http.server, json, os, re, sys
os.chdir(os.path.dirname(os.path.abspath(__file__)))
class H(http.server.SimpleHTTPRequestHandler):
    protocol_version='HTTP/1.1'
    def log_message(self,*a): pass
    def guess_type(self,p): return 'video/quicktime' if p.endswith('a.orig') else 'video/mp4' if p.endswith('b.orig') else super().guess_type(p)
    def end_headers(self): self.send_header('Accept-Ranges','bytes'); self.send_header('Cache-Control','no-cache'); super().end_headers()
    def do_POST(self):
        d=self.rfile.read(int(self.headers['Content-Length'])); open('media/results.jsonl','ab').write(d+b'\n')
        self.send_response(204); self.send_header('Content-Length','0'); self.end_headers()
    def do_GET(self):
        m=re.match(r'bytes=(\d+)-(\d*)$',self.headers.get('Range','')); p=self.translate_path(self.path)
        if not m or not os.path.isfile(p): return super().do_GET()
        n=os.path.getsize(p); a=int(m[1]); b=min(int(m[2] or n-1),n-1)
        if a>=n: return self.send_error(416)
        self.send_response(206); self.send_header('Content-Type',self.guess_type(p)); self.send_header('Content-Range',f'bytes {a}-{b}/{n}'); self.send_header('Content-Length',str(b-a+1)); self.end_headers()
        with open(p,'rb') as f:
            f.seek(a); left=b-a+1
            try:
                while left>0:
                    d=f.read(min(1<<18,left)); 
                    if not d: break
                    self.wfile.write(d); left-=len(d)
            except (BrokenPipeError,ConnectionResetError): self.close_connection=True
port=int(sys.argv[1]) if len(sys.argv)>1 else 8203
print(f'http://localhost:{port}/',flush=True)
http.server.ThreadingHTTPServer(('127.0.0.1',port),H).serve_forever()
