import os, json, getpass, webbrowser, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from datetime import datetime

BASE = 'http://127.0.0.1:8765'
KEY = os.getenv('OPENAI_API_KEY')
MODEL = os.getenv('OPENAI_MODEL','gpt-6.1-terra')

def answer(q, lang, detail):
    tamil = lang == 'ta'
    command = q.lower().strip(' .?!')
    if command in ('hello','hi','வணக்கம்'):
        return 'வணக்கம் அன்பு! என்ன உதவி வேண்டும்?' if tamil else 'Hi Anbu! How can I help?'
    if command in ('time','what time is it','மணி என்ன','இப்போ மணி என்ன'):
        return ('இப்போது ' if tamil else 'Local time is ') + datetime.now().strftime('%I:%M %p')
    if not KEY:
        return 'Demo mode. Restart with an API key for AI answers.'
    prompt = ('You are Spidey, a bilingual tutor. Understand Tamil, Tanglish and English. '
              'Keep code and identifiers intact. Admit uncertainty. No device access or live search. '
              + ('Explain step by step with examples.' if detail else 'Answer in one to three short sentences unless code is needed.')
              + (' Reply in Tamil.' if tamil else ' Reply in English.'))
    body = dict(model=MODEL,input=q,instructions=prompt,store=False,max_output_tokens=3000 if detail else 900)
    req = urllib.request.Request('https://api.openai.com/v1/responses',json.dumps(body).encode(),
        {'Authorization':'Bearer '+KEY,'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(req,timeout=45) as response:
            data=json.load(response)
        result='\n'.join(part['text'] for item in data['output'] for part in item.get('content',[]) if part.get('type')=='output_text')
        return (result or 'No text returned. Try a shorter question.') + (' [Incomplete]' if data.get('status')=='incomplete' else '')
    except urllib.error.HTTPError as e:
        return f'API error {e.code}. Check your key, billing, rate limits and model access.'
    except (OSError,ValueError,KeyError):
        return 'Could not read the API response. Check your connection and try again.'

class Handler(BaseHTTPRequestHandler):
    def reply(self,body,kind='text/plain'):
        self.send_response(200)
        self.send_header('Content-Type',kind+'; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Frame-Options','DENY')
        self.end_headers()
        self.wfile.write(body.encode())
    def do_GET(self):
        if self.path!='/' or self.headers.get('Host')!=BASE[7:]:
            return self.send_error(404)
        self.reply(Path(__file__).with_name('index.html').read_text(encoding='utf8').replace('MODE_LABEL',MODEL if KEY else 'Demo mode'),'text/html')
    def do_POST(self):
        if self.path!='/ask' or self.headers.get('Origin')!=BASE or self.headers.get('Host')!=BASE[7:]:
            return self.send_error(403)
        try:
            n=int(self.headers['Content-Length'])
            if not 0<n<=64000: raise ValueError
            d=json.loads(self.rfile.read(n))
            q=d['q'].strip()
            if not q or len(q)>12000: raise ValueError
        except (ValueError,KeyError,TypeError,AttributeError):
            return self.send_error(400)
        self.reply(answer(q,d.get('lang'),d.get('detail') is True))

if __name__=='__main__':
    server=ThreadingHTTPServer(('127.0.0.1',8765),Handler)
    if not KEY:
        KEY=getpass.getpass('OpenAI API key (hidden). Press Enter for demo: ').strip()
    print(BASE,'  Ctrl+C to stop')
    webbrowser.open(BASE)
    try: server.serve_forever()
    except KeyboardInterrupt: server.server_close()
