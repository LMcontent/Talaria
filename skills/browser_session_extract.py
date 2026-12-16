from talaria.providers.base import ToolSpec

import json
import re
import threading
from datetime import datetime, timezone
from urllib.parse import urlparse


def _local_cdp(endpoint):
    p = urlparse(endpoint)
    host = (p.hostname or '').lower()
    return p.scheme in ('http', 'https') and host in ('127.0.0.1', 'localhost', '::1') and 1 <= (p.port or 0) <= 65535


def _clean(value, limit=20000):
    return re.sub(r'\s+', ' ', str(value or '')).strip()[:limit]


def browser_session_extract(cdp_endpoint: str = 'http://127.0.0.1:9222', page_index: int = 0, selectors: str = '') -> str:
    """Extract structured content from a page in a user-started local Chrome CDP session."""
    if not _local_cdp(cdp_endpoint):
        return 'ERROR: cdp_endpoint must be a local endpoint such as http://127.0.0.1:9222.'
    if page_index < 0 or page_index > 100:
        return 'ERROR: page_index must be between 0 and 100.'
    wanted = [x.strip() for x in (selectors or '').split('|') if x.strip()][:30]
    out, errors = [], []

    def worker():
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as pw:
                browser = pw.chromium.connect_over_cdp(cdp_endpoint, timeout=10000)
                pages = [p for context in browser.contexts for p in context.pages]
                if not pages:
                    out.append('ERROR: no open pages found in the connected browser.')
                    return
                if page_index >= len(pages):
                    out.append(json.dumps({'error': 'page_index out of range', 'pages': [{'index': i, 'url': p.url} for i, p in enumerate(pages)]}, ensure_ascii=False, indent=2))
                    return
                page = pages[page_index]
                data = page.evaluate('''() => {
                    const clean = s => (s || '').replace(/\\s+/g, ' ').trim();
                    const meta = {};
                    document.querySelectorAll('meta[name],meta[property]').forEach(x => {
                        const k=x.getAttribute('name')||x.getAttribute('property');
                        if(k) meta[k]=clean(x.getAttribute('content')).slice(0,500);
                    });
                    const jsonld=[];
                    document.querySelectorAll('script[type="application/ld+json"]').forEach(x=>{
                        try { const v=JSON.parse(x.textContent); jsonld.push(...(Array.isArray(v)?v:[v])); } catch(e) {}
                    });
                    const tables=[];
                    document.querySelectorAll('table').forEach(t=>{
                        if(tables.length>=10)return;
                        const rows=[];
                        t.querySelectorAll('tr').forEach(r=>{
                            if(rows.length>=100)return;
                            const cells=[...r.querySelectorAll('th,td')].map(c=>clean(c.innerText).slice(0,500));
                            if(cells.length)rows.push(cells);
                        });
                        if(rows.length)tables.push(rows);
                    });
                    return {title:clean(document.title),url:location.href,h1:[...document.querySelectorAll('h1')].slice(0,5).map(x=>clean(x.innerText)),meta,jsonld:jsonld.slice(0,10),tables,text:clean(document.body?.innerText).slice(0,30000)};
                }''')
                result = {'checked_at_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'page_index': page_index, 'url': data.get('url', page.url), 'title': data.get('title',''), 'h1': data.get('h1',[]), 'meta': data.get('meta',{}), 'jsonld': data.get('jsonld',[]), 'tables': data.get('tables',[]), 'selector_results': {}, 'text_excerpt': data.get('text','')[:10000], 'notes': []}
                for selector in wanted:
                    try:
                        loc=page.locator(selector).first
                        result['selector_results'][selector] = _clean(loc.text_content(),5000) if loc.count() else None
                    except Exception as exc:
                        result['selector_results'][selector] = 'selector error: '+exc.__class__.__name__
                body=(data.get('text') or '').lower()
                if any(x in body for x in ('captcha','verify you are human','antibot challenge','доступ ограничен','робот')):
                    result['notes'].append('Anti-bot or CAPTCHA text detected; no bypass was attempted.')
                out.append(json.dumps(result, ensure_ascii=False, indent=2))
                browser.close()
        except Exception as exc:
            errors.append(exc)

    t=threading.Thread(target=worker, daemon=True); t.start(); t.join(45)
    if t.is_alive(): return 'ERROR: CDP extraction timed out after 45 seconds.'
    if errors: return f'ERROR: browser_session_extract failed: {errors[0]}'
    return out[0] if out else 'ERROR: no result.'

TOOLS=[ToolSpec(name='browser_session_extract',description='Extracts structured data from any page already open in a user-started local Chrome connected via CDP.',input_schema={'type':'object','properties':{'cdp_endpoint':{'type':'string','description':'Local Chrome CDP endpoint, default http://127.0.0.1:9222.'},'page_index':{'type':'integer','description':'Open-tab index, default 0.'},'selectors':{'type':'string','description':'Optional CSS selectors separated by |.'}},'required':[]},handler=browser_session_extract)]
