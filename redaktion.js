  const byId = id => document.getElementById(id);
  const fromDay=byId('from-day'), toDay=byId('to-day'), genre=byId('genre');
  const both=byId('both'), savedOnly=byId('saved-only'), theme=byId('theme');
  const info=byId('setting-status'), crossInfo=byId('cross-status');
  const otherName = SITE_NAME==='Styrelsesnyt' ? 'Ministerienyt' : 'Styrelsesnyt';
  const otherBase = new URL(document.querySelector('.brand-link:not(.active)').href);
  const savedKey='ministerienyt.saved.v1', themeKey='ministerienyt.theme.v1';
  const readLocal = (key, fallback) => {
    try {return JSON.parse(localStorage.getItem(key)) ?? fallback;} catch {return fallback;}
  };
  function storeLocal(key,value) {
    try {localStorage.setItem(key,JSON.stringify(value)); return true;}
    catch {info.textContent='Browseren tillader ikke lokal lagring. Valget gælder kun i dette faneblad.'; return false;}
  }
  let saved=new Set(readLocal(savedKey,[])), results=[], otherRecords=null, otherPromise, cachedPool, ownRef;
  const localFormat = new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Copenhagen',year:'numeric',month:'2-digit',day:'2-digit'});
  function indexRecord(r, i, rows, view=SITE_NAME) {
    r.view=view;
    r.key=view+':'+r.id;
    r.names=recordSources(r);
    r.ms=Date.parse(r.published);
    r.day=r.day || localFormat.format(r.ms);
    if(!r.order){
      const seen=Date.parse(r.first_seen);
      r.order=r.ms%86400000===0 && seen>r.ms && localFormat.format(seen)===r.day ? seen : r.ms;
    }
    return r;
  }
  function compareRecords(a,b) {
    return Number(b.isNew)-Number(a.isNew) || (a.day===b.day ? b.order-a.order : a.day<b.day?1:-1);
  }
  function mergedRecords(){
    if(!cachedPool || ownRef!==records){
      ownRef=records;
      cachedPool=otherRecords ? records.concat(otherRecords).sort(compareRecords) : records;
    }
    return cachedPool;
  }
  function readTerms(q){
    return Array.from(q.replace(/[“”„]/g,'"').matchAll(/(-?)(?:"([^"]+)"|([^\s"]+))/g),
      m=>({word:(m[2]||m[3]).trim(),exclude:m[1]==='-'})).filter(t=>t.word);
  }
  function markText(element, text, terms){
    if(!element) return;
    const value=text.toLocaleLowerCase('da-DK'), spans=[];
    for(const term of terms){
      if(term.exclude) continue;
      for(let pos=value.indexOf(term.word);pos>=0;pos=value.indexOf(term.word,pos+term.word.length)){
        spans.push([pos,pos+term.word.length]);
      }
    }
    element.textContent='';
    let end=0;
    for(const [a,b] of spans.sort((x,y)=>x[0]-y[0])){
      if(b<=end) continue;
      const mark=document.createElement('mark');
      mark.textContent=text.slice(Math.max(a,end),b);
      element.append(text.slice(end,Math.max(a,end)),mark);
      end=b;
    }
    element.append(text.slice(end));
  }
  function updateSave(btn,r){
    const active=saved.has(r.key);
    btn.textContent=active?'★ Gemt':'☆ Gem';
    btn.setAttribute('aria-pressed',String(active));
    btn.setAttribute('aria-label',(active?'Gemt – fjern fra gemte: ':'Gem: ')+r.title);
  }
  function draw(record, terms){
    const card=createCard(record);
    let star=card.querySelector('.save9');
    if(!star){
      star=document.createElement('button');
      star.className='save9';star.type='button';
      card.querySelector('.card-actions').append(star);
      star.onclick=()=>{
        saved.has(record.key)?saved.delete(record.key):saved.add(record.key);
        storeLocal(savedKey,[...saved]);
        updateSave(star,record);updateControls();
        if(savedOnly.checked) applyFilters(false).then(()=>savedOnly.focus({preventScroll:true}));
      };
      const label=document.createElement('span');
      label.className='view-label';label.textContent=record.view;
      card.querySelector('.meta').prepend(label);
    }
    card.querySelector('.view-label').hidden=!both.checked;
    updateSave(star,record);
    const signature=JSON.stringify(terms);
    if(record.highlight!==signature && (record.highlight || terms.length)){
      markText(card.querySelector('h2 a')||card.querySelector('h2'),record.title,terms);
      markText(card.querySelector('p'),record.description||'',terms);
    }
    record.highlight=signature;
    return card;
  }
  async function getData(url){
    const control=new AbortController(), timer=setTimeout(()=>control.abort(),18000);
    try{
      const response=await fetch(url,{cache:'no-cache',signal:control.signal});
      if(!response.ok || response.headers.get('X-Saved-Archive')) throw Error('Data utilgængelige');
      return await response.json();
    } finally {clearTimeout(timer);}
  }
  let crossSources, requestedSource='', otherNew=0;
  function combinedNewCount(){return newCount+(both.checked?otherNew:0);}
  function syncCrossSources(){
    if(!crossSources) return;
    if(!both.checked){crossSources.remove();return;}
    if(!crossSources.isConnected)sourceSelect.append(crossSources);
    if(requestedSource && !sourceSelect.value)sourceSelect.value=requestedSource;
    requestedSource='';
  }
  async function otherArchive(){
    if(otherRecords) return;
    if(otherPromise) return otherPromise;
    otherPromise=(async()=>{
      crossInfo.textContent='Henter også '+otherName+'…';
      try{
        const data=await getData(new URL('reader.json',otherBase));
        if(!data.shards.length) throw Error();
        const seen=readLocal(otherName.toLowerCase()+'.seenArticleIds.v2',null);
        const ids=new Set(seen||[]);
        const last=Date.parse(localStorageSafe(otherName.toLowerCase()+'.lastVisit.v2'));
        const parts=await Promise.all(data.shards.map(async shard=>{
          if(!/^archive\/20\d\d\.json$/.test(shard.url)) throw Error();
          const part=await getData(new URL(shard.url,otherBase));
          if(part.year!==shard.year || part.items.length!==part.count || part.count<shard.count) throw Error();
          return part.items;
        }));
        const unique=new Set();
        const valid=u=>/^https?:\/\//i.test(u||'');
        otherRecords=parts.flat().map(r=>{
          if(!r.id || unique.has(r.id) || !r.title || !r.search || !r.sources || !valid(r.url) ||
             !Number.isFinite(Date.parse(r.published)) || (r.notice&&!valid(r.replacement)) ||
             (r.also||[]).some(a=>!valid(a.url))) throw Error();
          unique.add(r.id);
          r.isNew=!!(last && seen && !ids.has(r.id) && !(r.aliases||'').split(' ').some(id=>ids.has(id)) &&
            Date.parse(r.first_seen)>=last && Date.parse(r.published)>=Math.min(last,Date.now()-LATE_DISCOVERY_GRACE_MS));
          return indexRecord(r,0,null,otherName);
        });
        crossSources=document.createElement('optgroup');
        crossSources.label=otherName;
        for(const f of data.feeds.filter(f=>f.kind==='Kilde').sort((a,b)=>a.name.localeCompare(b.name,'da')))
          crossSources.append(new Option(f.name,norm(f.name)));
        otherNew=otherRecords.filter(r=>r.isNew).length;
        cachedPool=null;
        crossInfo.textContent='';
      }catch{
        crossInfo.textContent=both.checked?otherName+' kunne ikke hentes. Kun '+SITE_NAME+' vises. Slå begge arkiver fra og til for at prøve igen.':'';
      }finally{otherPromise=null;}
    })();
    return otherPromise;
  }
  function localStorageSafe(key){try{return localStorage.getItem(key);}catch{return null;}}
  // Afslut paneler uden at nulstille læserens valg.
  const panel=(name,open)=>{
    const button=byId(name);
    button.setAttribute('aria-expanded',String(open));
    byId(button.getAttribute('aria-controls')).hidden=!open;
  };
  function closePanels(){
    favoritesMenu.open=topicsMenu.open=false;
    panel('filters9',false);
    panel('tools9',false);
  }
  for(const name of ['filters9','tools9']) byId(name).onclick=()=>{
    const open=byId(name).getAttribute('aria-expanded')!=='true';
    closePanels();
    if(open) panel(name,true);
    if(open && name==='tools9') loadFeeds();
  };
  for (const [menu,other] of [[favoritesMenu,topicsMenu],[topicsMenu,favoritesMenu]]) {
    menu.addEventListener('toggle',()=>{if(menu.open) other.open=false;});
  }
  document.addEventListener('click',event=>{
    if(!event.target.closest('.favorites-menu, #mobile-favorites')){
      favoritesMenu.open=topicsMenu.open=false;
    }
  });
  const shortKey='ministerienyt.compactTitles.v1';
  const shortList=byId('short-list');
  function setShort(on){
    shortList.checked=on;
    list.classList.toggle('headlines',on);
  }
  setShort(readLocal(shortKey,false)===true);
  shortList.onchange=()=>{
    setShort(shortList.checked);
    storeLocal(shortKey,shortList.checked);
    activeFilters();
  };
  window.addEventListener('storage',e=>{
    if(e.key===shortKey) setShort(readLocal(shortKey,false)===true);
  });
  function activeFilters(){
    const area=byId('active-filters');
    const fragment=document.createDocumentFragment();
    const add=(name,clear,detail=name)=>{
      const tag=document.createElement('button');
      tag.type='button';
      tag.textContent=name+' ×';
      tag.title=detail;
      tag.setAttribute('aria-label',name+' – fjern filter'+(name===detail?'':': '+detail));
      tag.onclick=()=>{
        clear();
        applyFilters(true).then(()=>byId('filters9').focus({preventScroll:true}));
      };
      fragment.append(tag);
    };
    if(both.checked) add('Begge arkiver',()=>{both.checked=false;requestedSource='';});
    if(savedOnly.checked) add('Gemte',()=>{savedOnly.checked=false;});
    if(mineOnly.getAttribute('aria-pressed')==='true')
      add(FAVORITES_LABEL,()=>mineOnly.setAttribute('aria-pressed','false'),[...favorites].join(', '));
    if(topicsOnly.getAttribute('aria-pressed')==='true')
      add('Mine emner',()=>topicsOnly.setAttribute('aria-pressed','false'),topics.join(', '));
    if(genre.value) add(genre.value,()=>{genre.value='';});
    const dateLabel=value=>value.split('-').reverse().join('.');
    if(fromDay.value) add('Fra '+dateLabel(fromDay.value),()=>{fromDay.value='';});
    if(toDay.value) add('Til '+dateLabel(toDay.value),()=>{toDay.value='';});
    if(selectedYear) add(selectedYear,()=>{selectedYear='';});
    area.replaceChildren(fragment);
    byId('filters9').classList.toggle('has-filter',area.childElementCount>0);
    const compact=shortList.checked;
    byId('tools9').title=compact?'Kun overskrifter er slået til. Skift visning under Mere.':'Del visning, hent CSV, vælg tema og følg nyheder';
  }
  function extraFilters(){return both.checked || savedOnly.checked || fromDay.value || toDay.value || genre.value;}
  function extraNotes(){
    return [both.checked?'Begge arkiver':'',genre.value,fromDay.value?'Fra '+fromDay.value:'',toDay.value?'Til '+toDay.value:''].filter(Boolean);
  }
  function updateControls(){
    const nSaved=[...saved].filter(k=>both.checked||k.startsWith(SITE_NAME+':')).length;
    byId('save-count').textContent=nSaved?'Gemte ('+nSaved+')':'Gemte';
    activeFilters();
    if(!both.checked) crossInfo.textContent='';
    if(!fromDay.value || !toDay.value || fromDay.value<=toDay.value){
      if(info.textContent.startsWith('Fra-dato')) info.textContent='';
    }else info.textContent='Fra-dato skal være før eller lig med til-dato.';
    byId('cross-hint').hidden=!both.checked;
  }
  function restoreExtra(p){
    fromDay.value=p.get('fra')||''; toDay.value=p.get('til')||''; genre.value=p.get('type')||'';
    both.checked=p.get('begge')==='1';
    if(both.checked)requestedSource=currentSource(p.get('kilde')||'');
  }
  function extraParams(url){
    for(const [k,v] of Object.entries({fra:fromDay.value,til:toDay.value,type:genre.value,begge:both.checked?'1':''}))
      v?url.searchParams.set(k,v):url.searchParams.delete(k);
  }
  function clearExtra(){
    requestedSource='';fromDay.value=toDay.value=genre.value=''; both.checked=savedOnly.checked=false;
    info.textContent='';crossInfo.textContent='';
  }
  for(const input of [fromDay,toDay,genre,both,savedOnly]) input.onchange=()=>{
    if(input===fromDay || input===toDay) periodDays=selectedYear='';
    if(input===both && !both.checked) requestedSource='';
    if(info.textContent.endsWith('eksporteret.'))info.textContent='';
    applyFilters(true);
  };
  function paint(){
    document.documentElement.dataset.theme=theme.value==='auto'?(matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light'):theme.value;
  }
  theme.value=readLocal(themeKey,'auto');
  theme.onchange=()=>{storeLocal(themeKey,theme.value);paint();};
  const media=matchMedia('(prefers-color-scheme: dark)');
  if(media.addEventListener) media.addEventListener('change',paint);
  paint();
  window.addEventListener('storage',e=>{
    if(e.key===savedKey){saved=new Set(readLocal(savedKey,[]));applyFilters();}
    if(e.key===themeKey){theme.value=readLocal(themeKey,'auto');paint();}
  });
  function download(name,content,type){
    const link=document.createElement('a');
    link.download=name;link.href=URL.createObjectURL(new Blob([content],{type:type+';charset=utf-8'}));
    document.body.append(link);link.click();link.remove();
    setTimeout(()=>URL.revokeObjectURL(link.href),30000);
  }
  function csvCell(value){
    const raw=String(value||'').replace(/[\r\n\t]+/g,' ');
    const safe=/^[\s\u0000-\u001f]*[+=@-]/.test(raw)?"'"+raw:raw;
    return '"'+safe.replace(/"/g,'""')+'"';
  }
  byId('csv').onclick=async()=>{
    if(!await ensureFullArchive() || savedArchive){info.textContent='Hent hele arkivet før eksport.';return;}
    await applyFilters();
    if(byId('csv').disabled || (both.checked&&!otherRecords))return;
    const rows=[['Dato','Visning','Kilde','Type','Overskrift','Uddrag','Oprindeligt link','Andre kilder','Bemærkning','Artikel-ID']];
    for(const r of results)rows.push([r.day,r.view,r.source,r.type,r.title,r.description,r.url,
      (r.also||[]).map(a=>a.source+': '+a.url).join(' | '),r.notice,r.id]);
    download((both.checked?'Begge-arkiver':SITE_NAME)+'-'+copenhagenDateKey(new Date())+'.csv',
      '\ufeff'+rows.map(row=>row.map(csvCell).join(';')).join('\r\n'),'text/csv');
    info.textContent=results.length+' resultater eksporteret.';
  };
  const pick=byId('rss-pick'), rssLink=byId('rss-url');
  let feeds=null, loadingFeeds=false;
  async function loadFeeds(){
    if(feeds || loadingFeeds) return;
    loadingFeeds=true;
    try{
      const data=await getData('reader.json');
      feeds=data.feeds.filter(f=>/^feeds\/[a-f0-9]{16}\.xml$/.test(f.path));
      for(const kind of ['Kilde','Emne']){
        const group=document.createElement('optgroup');group.label=kind;
        for(const f of feeds.filter(x=>x.kind===kind).sort((a,b)=>a.name.localeCompare(b.name,'da')))
          group.append(new Option(f.name,f.path));
        pick.append(group);
      }
    }catch{info.textContent='Kun det samlede RSS-feed er tilgængeligt lige nu.';}
    finally{loadingFeeds=false;}
  }
  pick.onchange=()=>{rssLink.href=pick.value;};
  byId('copy-rss').onclick=async()=>{if(await copyText(rssLink.href))info.textContent='RSS-link kopieret.';};
  byId('opml').onclick=async()=>{
    await loadFeeds();
    const chosen=(feeds||[]).filter(f=>f.kind==='Kilde'&&favorites.has(norm(f.name)));
    if(!chosen.length){info.textContent=feeds?'Vælg først dine kilder under '+FAVORITES_LABEL+'.':'Kildelisten er ikke klar.';return;}
    const doc=document.implementation.createDocument(null,'opml');
    doc.documentElement.setAttribute('version','2.0');
    const head=doc.createElement('head'),body=doc.createElement('body'),title=doc.createElement('title');
    title.textContent=SITE_NAME+' – mine kilder'; head.append(title);doc.documentElement.append(head,body);
    for(const f of chosen){
      const node=doc.createElement('outline');node.setAttribute('type','rss');node.setAttribute('text',f.name);
      node.setAttribute('xmlUrl',new URL(f.path,location).href);body.append(node);
    }
    download(SITE_NAME+'.opml',new XMLSerializer().serializeToString(doc),'text/xml');
  };
  const alertKey=SITE_NAME+'.notify.v1', notify=byId('notify9');
  const supported=window.isSecureContext && 'Notification' in window;
  function showAlertChoice(){
    const active=!!(supported && Notification.permission==='granted' && readLocal(alertKey,null));
    notify.disabled=!supported || Notification.permission==='denied';
    notify.textContent=!supported?'Beskeder understøttes ikke her':notify.disabled?'Beskeder er blokeret i browseren':active?'Slå beskeder fra':'Slå beskeder til';
    notify.setAttribute('aria-pressed',String(active));
  }
  function localChoices(){
    return {selected:new Set(readLocal(FAVORITES_KEY,[]).map(currentSource)),words:readLocal(TOPICS_KEY,[]).map(norm).filter(Boolean)};
  }
  notify.onclick=async()=>{
    const {selected,words}=localChoices();
    info.textContent='';
    if(notify.getAttribute('aria-pressed')==='true')storeLocal(alertKey,null);
    else if(!selected.size && !words.length)info.textContent='Gem først mindst én favoritkilde eller ét emne i denne browser.';
    else try{
      if(await Notification.requestPermission()==='granted')storeLocal(alertKey,{since:Date.now(),ids:currentIds});
    }catch{info.textContent='Beskeder kunne ikke aktiveres i denne browser.';}
    showAlertChoice();
  };
  showAlertChoice();
  let checking=false;
  async function checkAlerts(){
    if(checking || !supported || Notification.permission!=='granted' || !readLocal(alertKey,null) || !navigator.onLine)return;
    checking=true;
    try{
      const data=await getData('recent.json');
      const old=readLocal(alertKey,null), stamp=Date.parse(data.updated);
      if(!old || !stamp || stamp<=old.since || stamp>Date.now()+300000)return;
      const {selected,words}=localChoices();
      const matches=data.items.filter(r=>!old.ids.includes(r.id) &&
        Date.parse(r.first_seen)>old.since && Date.parse(r.published)>=Date.now()-LATE_DISCOVERY_GRACE_MS &&
        (recordSources(r).some(x=>selected.has(x)) || words.some(w=>r.search.includes(w))));
      if(matches.length){
        const body=matches[0].title+(matches.length>1?' (+'+(matches.length-1)+')':'');
        const options={tag:alertKey,body,data:{url:new URL('./',location).href}};
        const worker=navigator.serviceWorker && await navigator.serviceWorker.getRegistration();
        if(worker && worker.scope===new URL('./',location).href && worker.showNotification)await worker.showNotification(SITE_NAME,options);
        else {
          const n=new Notification(SITE_NAME,options);
          n.onclick=()=>{window.focus();location.reload();};
        }
      }
      if(readLocal(alertKey,null)?.since===old.since) storeLocal(alertKey,{since:stamp,ids:data.items.map(r=>r.id)});
    }catch{ /* En netfejl må ikke flytte senest kontrolleret. */ }
    finally{checking=false;}
  }
  setInterval(checkAlerts,300000);
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)checkAlerts();});
  
