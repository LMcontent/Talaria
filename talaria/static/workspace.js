(() => {
  const $ = id => document.getElementById(id);
  const all = s => [...document.querySelectorAll(s)];
  const el = (tag,text='',cls='') => Object.assign(document.createElement(tag),{textContent:text,className:cls});
  let timer,chatId, busy=0, attached=[],touched=0;
  function notice(msg) {
    $('notice').textContent=msg; $('notice').hidden=false; clearTimeout(timer);
    timer=setTimeout(()=>$('notice').hidden=true,4200);
  }
  function action(label,fn,cls='') {
    const b=el('button',label,cls); b.type='button';
    b.onclick=async()=>{b.disabled=true; try {await fn(b);}catch(e){notice(e.message);}finally{b.disabled=false;}};
    return b;
  }
  async function api(url,body) {
    const options={cache:'no-store',headers:{'X-Talaria':'studio'}};
    if(body){options.method='POST';options.body=body instanceof FormData?body:JSON.stringify(body);
      if(!(body instanceof FormData))options.headers['Content-Type']='application/json';}
    const r=await fetch('/api/'+url,options), data=await r.json().catch(()=>({}));
    if(!r.ok)throw Error(data.error || (r.status===409?'Состояние изменилось. Обновите страницу.':'Не удалось выполнить действие · '+r.status));
    return data;
  }
  const go=key=>document.querySelector(`[data-page="${key}"]`).click();
  function draft(text){go('chat');$('input').value=text;$('input').dispatchEvent(new Event('input'));$('input').focus();}
  function card(title,desc=''){
    const c=el('article','','surface');c.append(el('strong',title));if(desc)c.append(el('p',desc));return c;
  }
  function field(parent,title,value='',kind='text'){
    const label=el('label',title),input=el(kind==='area'?'textarea':'input');
    if(kind!=='area')input.type=kind;
    if(kind==='checkbox')input.checked=value;else input.value=value;
    label.append(input);parent.append(label);return input;
  }
  const format=n=>n>1048576?(n/1048576).toFixed(1)+' МБ':Math.ceil(n/1024)+' КБ';
  const providerTitle={unsloth:'Unsloth · LAN',claude:'Anthropic · Claude',openai_compat:'OpenAI Compatible'};
  let revision=0;
  async function render(key){
    const version=++revision;
    const root=$(key);
    if(!['overview','knowledge','research','automation','models','preferences-page','tools'].includes(key))return;
    if(key!=='tools')root.replaceChildren(el('h2',$('page-title').textContent));
    const data=await api('studio'); if(version!==revision)return;
    const opts=data.settings;
    if(key==='overview'){
      const activeJobs = data.jobs.filter(j=>j.enabled);
      const stats=el('div','','stats');
      for(const [k,v] of [['Диалоги',data.chats],['Токены сеанса',data.usage.total_tokens.toLocaleString()],['Задачи включены',data.jobs.filter(j=>j.enabled).length]]){
        const c=el('div',k);c.append(el('strong',v));stats.append(c);
      }
      root.append(stats);
      const disk=card('Хранилище рабочей папки',`Свободно ${(data.free/2**30).toFixed(1)} из ${(data.total/2**30).toFixed(1)} ГБ`);
      const meter=el('progress');meter.max=data.total;meter.value=data.total-data.free;disk.append(meter);
      const running=await api('activity');
      root.append(card('Модель диалога',$('model-value').textContent+' · '+$('role-value').textContent+' · '+$('access-value').textContent),disk,
        card('Состояние агента',[$('input').disabled?'Генерация':'Готов',running.cron?'Задача выполняется':'',running.autonomous?'Автономная работа':''].filter(Boolean).join(' · ')),
        action('Обновить',()=>render(key)),action('Открыть диалоги',()=>go('chat')));
      if(activeJobs.length){
        root.append(el('h3','Включённые задачи · UTC'));
        for(const job of activeJobs.slice(0,5))root.append(card(job.name || 'Задача '+job.id,job.schedule));
        root.append(action('Управление расписанием',()=>go('automation')));
      }
    }
    if(key==='models'){
      root.append(el('p','Смена модели относится к веб-чатам. Фоновые задачи продолжают использовать исходное подключение.'));
      const connection=card('Добавить или заменить подключение','Временно для всех вкладок до перезапуска. Ключ хранится в памяти сервера. Не вводите его в недоверенной сети.');
      const service=el('select');service.setAttribute('aria-label','Провайдер');
      for(const [id,title] of Object.entries(providerTitle))service.add(new Option(title,id));
      connection.append(service);
      const url=field(connection,'Адрес API'),mid=field(connection,'Модель'),secret=field(connection,'Новый API-ключ','','password');
      secret.autocomplete='new-password';service.onchange=()=>{
        url.parentNode.hidden=service.value==='claude';url.value=data.endpoints[service.value]||'';
        mid.value=data.models[service.value]||(service.value==='unsloth'?'default':'');secret.value='';
      };service.onchange();
      connection.append(action('Подключить',async()=>{
        if($('input').value||attached.length)throw Error('Сначала сохраните черновик.');
        if(!confirm('Изменить подключение для всех веб-чатов и обновить страницу? Проверьте адрес сервера.'))return;
        await api('connection',{provider:service.value,url:url.value,model:mid.value,key:secret.value});secret.value='';location.reload();
      },'primary'));
      for(const [k,v] of Object.entries(data.models)){
        const c=card(providerTitle[k]||k,data.endpoints[k] || 'Anthropic API');
        if(data.temporary.includes(k))c.append(action('Вернуть исходное подключение',async()=>{
          if(confirm('Сбросить подключение и перезагрузить страницу?')){await api('connection',{provider:k,reset:true});location.reload();}
        }));
        const model=field(c,'ID модели',v);
        if(k==='unsloth')c.append(action('Проверить подключение',async b=>{
          const result=await api('unsloth/models');b.textContent=`API доступен · ${result.ms} мс`;
          c.querySelector('.model-list')?.remove();const list=el('div','','model-list');
          for(const m of result.models)list.append(action((m.loaded?'● ':'')+m.id,()=>{model.value=m.id;}));c.append(list);
        }));
        c.append(action('Выбрать в чате',async()=>{
          if(model.value!==v)await api('studio/settings',{[k+'_model']:model.value});
          const select=$('backend');select.value=k;select.selectedOptions[0].textContent=k+' · '+model.value;
          if($('studio-id'))$('studio-id').value='';select.dispatchEvent(new Event('change',{bubbles:true}));go('chat');
        },'primary'));root.append(c);
      }
      root.append(connection);
    }
    if(key==='preferences-page'){
      const c=card('Параметры веб-агента','Сохраняются в рабочей папке. Отдельный CLI и фоновые процессы используют собственные настройки.');
      const labels={max_turns:'Шагов агента · 1–100',max_history_turns:'Сообщений истории · 1–500',unsloth_tool_limit:'Лимит инструментов · 0–200',unsloth_context_tokens:'Контекст Unsloth · 0 = неизвестно',unsloth_timeout_seconds:'Тайм-аут Unsloth, с · 5–3600',recall_tool_errors:'Подсказывать прошлые решения',experience_log:'Собирать статистику инструментов'};
      const fields=Object.entries(labels).map(([k,label])=>[k,field(c,label,opts[k],typeof opts[k]==='boolean'?'checkbox':'number')]);
      c.append(action('Сохранить',async()=>{await api('studio/settings',Object.fromEntries(fields.map(([k,f])=>[k,f.type==='checkbox'?f.checked:Number(f.value)])));notice('Настройки сохранены');},'primary'));
      root.append(c,action('Сменить тему',()=>$('theme').click()),action('Открыть рабочую папку',()=>$('open-workspace-btn').click()));
    }
    if(key==='tools'){
      if(!$('tools-list').querySelector('.tool-item'))await loadTools();
      const [stats,catalog]=await Promise.all([api('learning'),api('tools')]);
      if(version!==revision)return;
      const names=new Map(catalog.categories.flatMap(c=>c.tools.map(t=>[t.name,t])));
      const off=new Set(opts.disabled);
      for(const item of all('.tool-item')){
        const name=item.dataset.tool;if(!names.has(name))continue;
        item.querySelector('.toggle-skill')?.remove();
        const info=el('div','','toggle-skill');
        const count=stats.tools.filter(t=>t.tool===name).reduce((n,t)=>n+t.calls,0);
        const toggle=field(info,`Версия ${data.versions[name]} · вызовов ${count}`,!off.has(name),'checkbox');
        toggle.onchange=async()=>{
          toggle.disabled=true;
          if(toggle.checked)off.delete(name);else off.add(name);
          try{await api('studio/settings',{disabled:[...off]});notice('Изменение применено к веб-чатам');}
          catch(e){notice(e.message);await render(key);}finally{toggle.disabled=false;}
        };
        item.append(info);
      }
    }
    if(key==='knowledge'){
      const notes=await api('knowledge');
      const c=card('Долговременная память','Общая для диалогов в этой рабочей папке.');
      const text=field(c,'Новая заметка','','area');
      c.append(action('Запомнить',async()=>{await api('knowledge',{text:text.value});await render(key);},'primary'));root.append(c);
      notes.notes.forEach((n,index)=>{
        const row=card('Заметка '+(index+1));const edit=field(row,'Содержание',n.text,'area');
        row.append(action('Сохранить',async()=>{await api('knowledge',{index,previous:n,text:edit.value});await render(key);}),
          action('Удалить',async()=>{if(confirm('Удалить заметку?')){await api('knowledge',{index,previous:n,delete:true});await render(key);}}));root.append(row);
      });
      root.append(el('h3','Документы'),action('Загрузить файл',()=>$('pick-files').click()));await fileList(root);
    }
    if(key==='research'){
      const c=card('Новое исследование','Разделяйте объекты и критерии точкой с запятой.');
      const goal=field(c,'Цель'),items=field(c,'Объекты сравнения'),criteria=field(c,'Критерии');
      c.append(action('Создать',async()=>{await api('research',{goal:goal.value,items:items.value,criteria:criteria.value});await render(key);},'primary'));root.append(c);
      for(const session of (await api('research')).sessions){
        const r=card(session.goal,session.criteria.join(' · '));
        r.append(el('p',session.items.map(i=>i.name+' ('+i.status+')').join(', ')));
        for(const fact of session.facts)r.append(el('p',`${fact.name} · ${fact.attribute}: ${fact.value} ${fact.unit||''} · ${fact.url||'источник не указан'}`));
        r.append(action('Продолжить в чате',()=>draft(`Используй research_workbench для сессии ${session.key}. Проверь статус и выполни следующий шаг по цели: ${session.goal}`)));root.append(r);
      }
    }
    if(key==='automation'){
      const c=card('Расписание · UTC','Задания выполняются без участия пользователя, пока запущен планировщик. Используется фоновая модель.');
      let editing=null;
      const name=field(c,'Название'),promptText=field(c,'Инструкция','','area');
      const frequency=el('select');for(const [id,title] of [['daily','Каждый день'],['weekly','Еженедельно'],['cron','Выражение cron']])frequency.add(new Option(title,id));c.append(frequency);
      const time=field(c,'Время UTC','09:00','time'),day=el('select');
      ['Вс','Пн','Вт','Ср','Чт','Пт','Сб'].forEach((n,i)=>day.add(new Option(n,i)));c.append(day);
      const expr=field(c,'Cron','0 9 * * *');
      frequency.onchange=()=>{day.hidden=frequency.value!=='weekly';expr.parentNode.hidden=frequency.value!=='cron';time.parentNode.hidden=frequency.value==='cron';};frequency.onchange();
      const save=action('Создать',async()=>{
        const [h,m]=time.value.split(':').map(Number);
        const schedule=frequency.value==='cron'?expr.value:`${m} ${h} * * ${day.hidden?'*':day.value}`;
        if(!confirm('Сохранить задание для фонового выполнения? '+schedule+' UTC'))return;
        await api('automation',{action:editing?'edit':'add',id:editing,name:name.value,prompt:promptText.value,schedule});await render(key);
      },'primary');c.append(save);root.append(c);
      for(const j of data.jobs){
        const r=card(j.name||'Задача '+j.id,j.schedule+' UTC · '+j.prompt);
        r.append(action('Изменить',()=>{editing=j.id;name.value=j.name;promptText.value=j.prompt;expr.value=j.schedule;frequency.value='cron';frequency.onchange();save.textContent='Сохранить';name.focus();}),
          action(j.enabled?'Приостановить':'Включить',async()=>{if(!j.enabled&&!confirm('Включить фоновое выполнение?'))return;await api('automation',{action:'toggle',id:j.id,enabled:!j.enabled});await render(key);}),
          action('Удалить',async()=>{if(confirm('Удалить задание?')){await api('automation',{action:'remove',id:j.id});await render(key);}}));root.append(r);
      }
    }
  }
  document.addEventListener('studio:page',e=>render(e.detail).catch(err=>notice(err.message)));
  function preview(path,url){
    const body=$('preview-body');body.replaceChildren(el('h3',path));
    const view=el(/\.pdf$/i.test(path)?'iframe':'img');view.src=url;view.title=path;body.append(view);$('preview').showModal();
  }
  $('preview').querySelector('.close').onclick=()=>{$('preview').close();$('preview-body').replaceChildren();};
  async function fileList(root){
    const files=(await api('files')).files;
    const box=el('div');root.append(box);
    for(const f of files){
      const url='/api/files/open?path='+encodeURIComponent(f.path);
      const row=card(f.path,format(f.size)+' · '+new Date(f.changed*1000).toLocaleString());
      if(/\.(png|jpe?g|gif|webp|pdf)$/i.test(f.path))row.append(action('Просмотр',()=>preview(f.path,url)));
      const link=el('a','Скачать');link.href=url+'&download=1';row.append(link,action('В чат',()=>{attach(f.path);go('chat');$('drawer').hidden=true;}));
      box.append(row);
    }
    if(!files.length)box.append(el('p','Пока нет документов.'));
  }
  async function files(){const root=$('file-results');root.replaceChildren();await fileList(root);}
  $('show-files').onclick=()=>{$('drawer').hidden=!$('drawer').hidden;if(!$('drawer').hidden)files().catch(e=>notice(e.message));};
  $('drawer').querySelector('.close').onclick=()=>$('drawer').hidden=true;
  function attach(path){
    if(attached.includes(path))return;
    attached.push(path);const chip=el('span',displayName(path));chip.title=path;
    chip.append(action('×',()=>{attached=attached.filter(x=>x!==path);chip.remove();}));$('attachments').append(chip);
  }
  async function upload(list){
    const knowledge=!$('knowledge').hidden && !$('panel').hidden;
    busy++;$('attach').disabled=true;
    try{for(const f of list){const data=new FormData();data.append('file',f);const row=await api('files',data);if(!knowledge)attach(row.path);}
      if(knowledge)await render('knowledge');else go('chat');notice('Файлы сохранены в рабочей папке');
    } catch(e){notice(e.message);}finally{busy--;$('attach').disabled=busy>0;}
  }
  $('attach').onclick=()=>$('pick-files').click();
  $('pick-files').onchange=e=>{upload([...e.target.files]);e.target.value='';};
  document.addEventListener('dragover',e=>{if(e.dataTransfer.types.includes('Files')){e.preventDefault();$('main').classList.add('drop');}});
  document.addEventListener('dragleave',e=>{if(!e.relatedTarget)$('main').classList.remove('drop');});
  document.addEventListener('drop',e=>{e.preventDefault();$('main').classList.remove('drop');if(e.dataTransfer.files.length)upload([...e.dataTransfer.files]);});
  const fileMarker='\n\nФайлы в рабочей папке (прочитай подходящим инструментом):\n';
  function displayName(path){return path.split('/').pop().replace(/_[a-f0-9]{10}(?=\.[^.]+$)/,'');}
  function decorate(){
    for(const pre of all('pre.codeblock:not([data-copy])')){
      pre.dataset.copy='1';pre.prepend(action('Копировать',async b=>{await navigator.clipboard.writeText(pre.querySelector('code').textContent);b.textContent='Скопировано';},'copy-code'));
    }
    all('.msg.user').forEach((msg,turn)=>{
      if(msg.dataset.actions)return;
      const text=msg.textContent;msg.dataset.actions='1';
      const split=text.lastIndexOf(fileMarker);
      const paths=split<0?[]:text.slice(split+fileMarker.length).split('\n');
      const clean=split<0?text:text.slice(0,split);
      if(paths.length){
        msg.textContent=clean;
        const chips=el('div','','file-chips');
        for(const path of paths){
          const url='/api/files/open?path='+encodeURIComponent(path);
          const chip=action('▧ '+displayName(path),()=>{
            if(/\.(png|jpe?g|gif|webp|pdf)$/i.test(path))preview(displayName(path),url);
            else window.location.assign(url+'&download=1');
          });
          chip.title=path;chips.append(chip);
        }
        msg.append(chips);
      }
      async function fork(edit){
        if($('input').disabled||busy||!chatId)return;
        if(($('input').value||attached.length)&&!confirm('Заменить текущий черновик?'))return;
        await api('branch',{chat:chatId,turn,text,edit});
        await loadHistory();await loadChats();draft(edit?clean:'');
        if(edit) paths.forEach(attach);
      }
      const actions=el('div','','message-actions');actions.append(action('Изменить и повторить',()=>fork(true)),action('Создать ветку',()=>fork(false)));msg.append(actions);
    });
  }
  new MutationObserver(decorate).observe($('messages-inner'),{childList:true,subtree:true});decorate();
  api('chats').then(r=>{if(!chatId)chatId=r.active_id;});
  document.addEventListener('studio:chat',e=>{if(chatId && chatId!==e.detail){attached=[];$('attachments').replaceChildren();}chatId=e.detail;});
  function approval(event){
    const box=$('approval'),field=box.querySelector('input');
    box.querySelector('p').textContent=event.kind+' · Выполнение с правами пользователя ОС';
    box.querySelector('pre').textContent=event.detail;
    box.querySelector('strong').textContent=event.prompt;
    field.hidden=!event.risky;field.value='';
    const decide=async answer=>{box.close();try{await api('decision',{id:event.id,answer});}catch(e){notice(e.message);}};
    $('deny').onclick=()=>decide('n');$('allow').onclick=()=>decide(event.risky?field.value:'y');
    box.oncancel=e=>{e.preventDefault();decide('n');};box.showModal();
  }
  window.studioChat={
    message(text){if(busy){notice('Дождитесь загрузки файлов');return '';}
      return attached.length?`${text||'Изучи вложения.'}${fileMarker}${attached.join('\n')}`:text;},
    begin(){attached=[];$('attachments').replaceChildren();$('steps').hidden=false;$('steps').textContent='Запрос отправлен';touched=0;},
    event(evt){
      if(evt.type==='approval'){approval(evt);$('steps').textContent='Ожидание подтверждения';}
      if(evt.type==='tool_call')$('steps').textContent=`Шаг ${++touched} · ${evt.name}`;
      if(evt.type==='tool_result')$('steps').textContent=`Шаг ${touched} · проверка результата`;
      if(evt.type==='chunk')$('steps').textContent='Формирование ответа';
    },
    finish(){$('steps').hidden=true;if($('approval').open)$('approval').close();if(!$('drawer').hidden)files().catch(e=>notice(e.message));},
    async pair(done){const promptText=prompt('Запрос без конфиденциальных данных');if(!promptText)return;
      const chosen=prompt('Проверенный ответ');if(!chosen)return;const rejected=prompt('Неудачный вариант');if(!rejected)return;
      await api('dataset',{prompt:promptText,chosen,rejected});done();}
  };
})();
