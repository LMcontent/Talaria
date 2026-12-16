(() => {
  const $ = id => document.getElementById(id);
  const all = selector => [...document.querySelectorAll(selector)];
  const mobile = matchMedia('(max-width: 760px)');
  $('tools').append($('tools-list'));
  $('activity').append($('activity-content'));
  document.querySelector('.sidebar-tools').remove();
  function nav(show) {
    document.body.classList.toggle('nav-hidden', !show);
    $('toggle-nav').setAttribute('aria-expanded', String(show));
  }
  const search = $('chat-filter');
  function filterHistory() {
    const query = search.value.trim().toLocaleLowerCase();
    const items = all('#chats-list .chat-item');
    for (const row of items) row.hidden = !row.querySelector('.chat-title').textContent.toLocaleLowerCase().includes(query);
    $('no-chats').hidden = !query || items.some(row => !row.hidden);
  }
  search.addEventListener('input', filterHistory);
  new MutationObserver(filterHistory).observe($('chats-list'), {childList:true});
  $('new-chat-btn').addEventListener('click', () => { search.value = ''; filterHistory(); });
  document.addEventListener('keydown', e => {
    if ((e.ctrlKey || e.metaKey) && e.code === 'KeyK') {
      e.preventDefault(); nav(true); search.focus(); search.select();
    }
  });
  nav(!mobile.matches);
  mobile.addEventListener('change', () => nav(!mobile.matches));
  $('toggle-nav').onclick = () => nav(document.body.classList.contains('nav-hidden'));
  function updateTheme() {
    const dark = document.documentElement.dataset.theme === 'dark';
    $('theme').title = dark ? 'Светлая тема' : 'Тёмная тема';
    $('theme').setAttribute('aria-label', $('theme').title);
  }
  $('theme').onclick = () => {
    const root = document.documentElement;
    root.dataset.theme = root.dataset.theme === 'dark' ? 'light' : 'dark';
    try { localStorage.setItem('talaria-theme', root.dataset.theme); } catch {}
    updateTheme();
  };
  updateTheme();
  function closePicks(except, restore) {
    for (const pick of all('.picker[open]')) {
      if (pick === except) continue;
      pick.open = false;
      if (restore) pick.querySelector('summary').focus();
    }
  }
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') { closePicks(null, true); if (mobile.matches) nav(false); }
  });
  for (const type of ['pointerdown', 'focusin']) {
    document.addEventListener(type, e => closePicks(e.target.closest('.picker'), false));
  }
  $('main').addEventListener('click', e => {
    if (mobile.matches && !e.target.closest('#topbar')) nav(false);
  });
  function settings() {
    const source = $('backend');
    const local = source.value === 'unsloth';
    const label = source.selectedOptions[0]?.textContent || '';
    const model = (local && $('studio-id')?.value) || label.split(' · ').slice(1).join(' · ');
    const provider = {unsloth:'Unsloth',claude:'Claude',openai_compat:'API'}[source.value] || source.value;
    const role = $('role-select').selectedOptions[0]?.textContent || 'Роль';
    const access = document.querySelector('.mode-btn.active')?.dataset.mode;
    const mode = {safe:'Safe', extreme:'Extreme', mega:'Mega Extreme'}[access] || 'Доступ';
    $('access-picker').dataset.mode = access || '';
    for (const [key, caption, value] of [['model','Модель',provider + (model && model !== 'default' ? ' · ' + model : '')], ['role','Роль',role], ['access','Доступ',mode]]) {
      const valueEl = $(key+'-value');
      valueEl.textContent = key === 'model' && $('composer').clientWidth < 525 && model && model !== 'default'
        ? model.split('/').pop().replace(/-GGUF$/i, '') : value;
      valueEl.parentNode.title = caption + ': ' + value;
      valueEl.parentNode.setAttribute('aria-label', caption + ': ' + value);
    }
  }
  new ResizeObserver(settings).observe($('composer'));
  document.addEventListener('talaria:settings', settings);
  $('agent-controls').addEventListener('change', e => {
    settings();
    if (e.target.id !== 'backend' || e.target.value !== 'unsloth') closePicks(null, true);
    if (['backend','studio-id'].includes(e.target.id)) $('perf').textContent = '';
  });
  settings();
  function page(key) {
    const chat = key === 'chat';
    $('panel').hidden = chat;
    $('messages').hidden = $('composer').hidden = !chat;
    for (const sheet of all('.sheet')) sheet.hidden = sheet.id !== key;
    for (const btn of all('[data-page]')) {
      btn.setAttribute('aria-pressed', String(btn.dataset.page === key));
      if (btn.dataset.page === key) $('page-title').textContent = btn.textContent;
    }
    if (mobile.matches) nav(false);
    $('panel').scrollTop = 0;
    document.dispatchEvent(new CustomEvent('studio:page', {detail:key}));
    if (key === 'learn') dashboard();
    if (key === 'tools') $('find-tool').focus();
  }
  all('[data-page]').forEach(b => b.onclick = () => page(b.dataset.page));
  $('new-chat-btn').addEventListener('click', () => page('chat'));
  $('chats-list').addEventListener('click', e => { if (!e.target.closest('a')) page('chat'); });
  all('[data-start]').forEach(b => b.onclick = () => {
    $('input').value = b.dataset.start;
    $('input').dispatchEvent(new Event('input'));
    $('input').focus();
  });
  $('find-tool').oninput = e => {
    const q = e.target.value.toLowerCase().trim();
    for (const group of all('.tool-category')) {
      const items = [...group.querySelectorAll('.tool-item')];
      for (const item of items) item.hidden = !item.textContent.toLowerCase().includes(q);
      group.hidden = !items.some(item => !item.hidden);
      group.classList.toggle('expanded', !!q);
    }
  };
  function el(tag, text) {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
  }
  async function dashboard() {
    const root = $('learn');
    root.replaceChildren(el('h2','Обучение'));
    const refresh = el('button','Обновить');
    refresh.onclick = dashboard;
    root.prepend(refresh);
    try {
      const res = await fetch('/api/learning', {cache:'no-store'});
      if (!res.ok) throw Error();
      const data = await res.json();
      if (!refresh.isConnected) return;
      const cards = el('div',''); cards.className = 'stats';
      for (const [title, value] of [['Вызовы',data.tools.reduce((n,t)=>n+t.calls,0)],['Ошибки',data.tools.reduce((n,t)=>n+t.errors,0)],['Уроки',data.lessons]]) {
        const card = el('div', title); card.append(el('strong',value)); cards.append(card);
      }
      root.append(cards,el('p',data.enabled ? 'До 10 000 последних вызовов. Отсутствие ошибки не гарантирует правильность ответа.' : 'Сбор статистики выключен.'));
      if (data.suggestions.length) root.append(el('h3','Рекомендации'),...data.suggestions.map(s => el('p',s)));
      if (data.trend?.length) {
        const chart = el('div',''); chart.className='trend';
        const max = Math.max(...data.trend.map(t => t.calls));
        for (const t of data.trend) {
          const bar = el('div',''); bar.title = `${t.day}: ${t.calls} вызовов, ошибок ${t.errors}`;
          const meter = el('div',''); meter.style.height = `${100*t.calls/max}px`;
          meter.style.background = `linear-gradient(to top,#c85943 ${100*t.errors/t.calls}%,var(--accent) 0)`;
          bar.append(el('small',t.calls),meter,el('small',t.day.slice(5))); chart.append(bar);
        }
        root.append(el('h3','Вызовы по дням · UTC'),chart,el('p','Красный участок — ошибки. Последние 14 дней с вызовами.'));
      }
      root.append(el('h3','Сравнение моделей'));
      if (!data.evaluations.length) root.append(el('p','Для проверки модели запустите в терминале: python -m talaria.evaluate "ID модели"'));
      for (const e of data.evaluations) root.append(el('p',`${e.model} · ${e.passed}/${e.total} тестов · ${e.seconds} с · ${e.ts} UTC`));
      root.append(el('h3','Обучающие наборы'));
      if (!Object.keys(data.datasets).length) root.append(el('p','Нет проверенных наборов. Отбор наблюдений: python -m talaria.review_dataset'));
      for (const [name, bytes] of Object.entries(data.datasets)) {
        const link=el('a',`${name} · ${(bytes/1024).toFixed(1)} КБ ↓`);
        link.href='/api/dataset/'+encodeURIComponent(name); root.append(link,el('br',''));
      }
      const pair=el('button','Добавить проверенную пару'); pair.style.float='none';
      pair.onclick=()=>window.studioChat.pair(dashboard); root.append(pair);
      root.append(el('h3','Инструменты по моделям'));
      if (!data.tools.length) { root.append(el('p','После первого вызова инструмента здесь появятся показатели.')); return; }
      const table = document.createElement('table');
      const head = table.insertRow();
      for (const label of ['Навык','Модель','Вызовы','Ошибки','Ср. время']) head.append(el('th',label));
      for (const t of data.tools) {
        const row = table.insertRow();
        for (const text of [t.tool,t.backend+' / '+t.model,t.calls,t.errors,t.ms+' мс']) row.insertCell().textContent = text;
      }
      const box = el('div',''); box.style.overflowX = 'auto'; box.append(table); root.append(box);
    } catch { root.append(el('p','Статистика временно недоступна.')); }
  }
})();
