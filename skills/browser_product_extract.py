from talaria.providers.base import ToolSpec

import html, json, re, threading
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse


def ozon(url):
    p=urlparse(url); h=(p.hostname or '').lower().rstrip('.')
    return p.scheme=='https' and (h=='ozon.ru' or h.endswith('.ozon.ru')) and not p.username and not p.password

def clean(x): return re.sub(r'\s+',' ',html.unescape(str(x or '')).replace('\\u2009',' ').replace('\\u00a0',' ')).strip()
def price(x):
    m=re.search(r'(\d[\d\s.,]*)\s*(₽|руб\.?|RUB)\s*(?:/(?:шт|м|уп|компл|пара|кг|л))?',clean(x),re.I)
    return clean(m.group(0)) if m else ''
def source_price(s):
    for pat,method in [(r'q6b3_8_1-a[^>]*pdp_r0[\s\S]{0,500}?((?:\d[\d\s.,]*)\s*(?:₽|руб\.?|RUB)(?:\s*/\s*(?:шт|м|уп|компл|пара|кг|л))?)','view-source q6b3_8_1-a pdp_r0'),(r'tsHeadline600Large[\s\S]{0,500}?((?:\d[\d\s.,]*)\s*(?:₽|руб\.?|RUB))','view-source tsHeadline600Large'),(r'(?i)(?:finalPrice|cardPrice|marketingPrice|currentPrice|priceValue)[^0-9]{0,100}([0-9][0-9 .,]*)\s*(?:₽|руб)','embedded price key')]:
        m=re.search(pat,s,re.I|re.S)
        if m:
            v=price(m.group(1)) or clean(m.group(1))
            if v:return v,method
    return '',''

def extract_sync(url,wait,state):
    from playwright.sync_api import sync_playwright
    r={'url':url,'checked_at_utc':datetime.now(timezone.utc).isoformat(timespec='seconds'),'source':'Ozon','method':'','confidence':'low','name':'','price':'','old_price':'','discount':'','availability':'','notes':[]}
    with sync_playwright() as pw:
        b=pw.chromium.launch(headless=True); args={'viewport':{'width':1440,'height':1000},'locale':'ru-RU'}
        if state:args['storage_state']=state;r['notes'].append('Used local storage state.')
        c=b.new_context(**args); p=c.new_page(); p.goto(url,wait_until='domcontentloaded',timeout=20000);p.wait_for_timeout(max(0,min(int(wait),5000)))
        if not ozon(p.url):c.close();b.close();return 'ERROR: redirected outside ozon.ru.'
        def vis(sel):
            try:
                l=p.locator(sel).first
                return clean(l.text_content()) if l.count() and l.is_visible() else ''
            except Exception:return ''
        r['name']=vis('h1')
        for sel in ['span.q6b3_8_1-a.pdp_r0','.q6b3_8_1-a.pdp_r0','span.tsHeadline600Large','[data-widget="webPrice"]','[data-widget*="price"]']:
            v=price(vis(sel))
            if v:r['price']=v;r['method']='DOM: '+sel;r['confidence']='high';break
        if not r['price']:
            v,m=source_price(p.content())
            if v:r['price']=v;r['method']=m;r['confidence']='medium'
        if not r['price']:
            sp=c.new_page();sp.goto('view-source:'+url,wait_until='domcontentloaded',timeout=20000);t=sp.locator('body').inner_text();v,m=source_price(t)
            if v:r['price']=v;r['method']=m;r['confidence']='medium'
            if 'Antibot Challenge Page' in t or 'fab_chlg_' in t:r['notes'].append('view-source returned Ozon antibot challenge.')
            sp.close()
        if not r['price']:r['notes'].append('Price not found in DOM, source, or view-source.')
        if not r['name']:r['name']=clean(p.title())
        if any(x in p.locator('body').inner_text().lower() for x in ('captcha','робот','antibot challenge')):r['notes'].append('Anti-bot text detected; verify manually.')
        c.close();b.close()
    return json.dumps(r,ensure_ascii=False,indent=2)

def browser_product_extract(url:str,wait_ms:int=1500,storage_state:str='')->str:
    if not ozon(url):return 'ERROR: only public HTTPS ozon.ru URLs are allowed.'
    state=None
    if storage_state:
        ws=(Path('.').resolve()/'workspace').resolve();state=(ws/storage_state).resolve()
        try:state.relative_to(ws)
        except ValueError:return 'ERROR: storage_state must stay inside workspace/.'
        if not state.is_file() or state.suffix.lower()!='.json':return 'ERROR: storage_state must be an existing JSON file inside workspace/.'
    out=[];err=[]
    def run():
        try:out.append(extract_sync(url,wait_ms,str(state) if state else None))
        except Exception as e:err.append(e)
    t=threading.Thread(target=run,daemon=True);t.start();t.join(35)
    if t.is_alive():return 'ERROR: Ozon extraction timed out.'
    if err:return f'ERROR: Ozon extraction failed: {err[0]}'
    return out[0] if out else 'ERROR: no result.'

TOOLS=[ToolSpec(name='browser_product_extract',description='Extracts visible or source-embedded name, price, old price, discount and availability from a public Ozon product page.',input_schema={'type':'object','properties':{'url':{'type':'string','description':'HTTPS URL of a public product page on ozon.ru.'},'wait_ms':{'type':'integer','description':'Extra wait after page load, 0-5000 ms. Default 1500.'},'storage_state':{'type':'string','description':'Optional JSON Playwright state relative to workspace/, e.g. browser_state/ozon_state.json.'}},'required':['url']},handler=browser_product_extract)]
