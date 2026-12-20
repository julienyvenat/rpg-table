/** Carnet du joueur (CDC Carnet du joueur, lot 1) : mes entrées, le carnet de groupe, la recherche, l'écriture ou la dictée
 * d'une note enregistrée au fil de l'eau, le partage d'un geste et les documents remis par le MJ (CJ-1, CJ-4, CJ-6, CJ-7,
 * CJ-10, CJ-11). Les entrées ne viennent que de réponses REST adressées à ce joueur : jamais de l'état ni de la salle. */
import {useCallback,useEffect,useRef,useState} from 'react';
import {api} from '../api';
import {op} from '../modes';
import type {Table} from '../hooks/useTable';

type Kind='note'|'npc'|'place'|'quest'|'item'|'document';
type Entry={id:string;kind:Kind;title:string;content:string;visibility:'private'|'group'|'player';shared_with?:string|null;source:string;version:number;mine:boolean;updated_at:string};
type Page={items:Entry[];total:number};
const KINDS:Kind[]=['note','npc','place','quest','item','document'];
const TEXT={
  fr:{title:'Carnet',mine:'Mes notes',group:'Groupe',all:'Tout',search:'Rechercher dans le carnet',empty:'Aucune entrée pour l’instant.',noMatch:'Aucune entrée ne correspond.',
    kinds:{note:'Note',npc:'Personnage',place:'Lieu',quest:'Quête',item:'Objet',document:'Document'} as Record<Kind,string>,
    write:'Écrire une note',edit:'Modifier la note',noteTitle:'Titre',noteText:'Texte',save:'Enregistrer',cancel:'Abandonner',dictate:'🎤 Dicter',stop:'⏹ Arrêter',
    dictateHint:'Dictée : touchez le micro de votre clavier, ou le bouton ci-dessus quand votre navigateur la permet.',draftSaved:'Brouillon enregistré',draftSaving:'Enregistrement…',draftFailed:'Brouillon non enregistré',
    shareGroup:'Partager au groupe',sharePlayer:'Partager avec…',shareChoose:'Un joueur',keep:'Reprendre en privé',remove:'Supprimer',exportPdf:'Exporter en PDF',inkNormal:'Encre normale',inkLight:'Encre légère',inkLabel:'Encre du PDF',exportFailed:'L’export a échoué. Réessayez.',removeAsk:'Supprimer cette entrée ?',
    private:'Privé · vous seul',groupShared:'Partagé avec le groupe',playerShared:'Partagé avec un joueur',fromGm:'Remis par le MJ',fromPlayer:'Partagé par un joueur',automatic:'Ajouté pendant la partie',
    failed:'Le carnet ne répond pas. Réessayez.',conflict:'Cette entrée a changé ailleurs : rechargée.',notice:'📜 Nouveau document',open:'Lire',more:'Voir plus',edited:'Modifié'},
  en:{title:'Notebook',mine:'My notes',group:'Group',all:'All',search:'Search the notebook',empty:'No entries yet.',noMatch:'No entry matches.',
    kinds:{note:'Note',npc:'Character',place:'Place',quest:'Quest',item:'Item',document:'Document'} as Record<Kind,string>,
    write:'Write a note',edit:'Edit the note',noteTitle:'Title',noteText:'Text',save:'Save',cancel:'Discard',dictate:'🎤 Dictate',stop:'⏹ Stop',
    dictateHint:'Dictation: tap the microphone on your keyboard, or the button above when your browser allows it.',draftSaved:'Draft saved',draftSaving:'Saving…',draftFailed:'Draft not saved',
    shareGroup:'Share with the group',sharePlayer:'Share with…',shareChoose:'A player',keep:'Make private again',remove:'Delete',exportPdf:'Export as PDF',inkNormal:'Normal ink',inkLight:'Light ink',inkLabel:'PDF ink',exportFailed:'The export failed. Try again.',removeAsk:'Delete this entry?',
    private:'Private · only you',groupShared:'Shared with the group',playerShared:'Shared with a player',fromGm:'Handed over by the GM',fromPlayer:'Shared by a player',automatic:'Added during the game',
    failed:'The notebook is not answering. Try again.',conflict:'This entry changed elsewhere: reloaded.',notice:'📜 New document',open:'Read',more:'Show more',edited:'Edited'},
};
const PAGE=30;
type Voice={start:()=>void;stop:()=>void;onresult:((e:any)=>void)|null;onend:(()=>void)|null;onerror:(()=>void)|null;lang:string;continuous:boolean;interimResults:boolean};
const recognition=():(new()=>Voice)|null=>{const w=window as any;return w.SpeechRecognition||w.webkitSpeechRecognition||null;};

/** CJ-4 : le MJ vient de remettre un document à ce joueur (avis privé : titre et identifiant, jamais le texte). */
export function useNotebookNotice(table:Table){
  const seen=useRef(new WeakSet<object>()),[fresh,setFresh]=useState<{entry_id:string;title:string}|null>(null),[count,setCount]=useState(0);
  useEffect(()=>{
    for(const event of table.game.events){
      if(event.type!=='notebook.document'||seen.current.has(event))continue;
      seen.current.add(event);
      if(typeof event.payload?.entry_id==='string'){setFresh({entry_id:event.payload.entry_id,title:String(event.payload.title||'')});setCount(n=>n+1);}
    }
  },[table.game.events]);
  return {fresh,count,clear:()=>setFresh(null)};
}

export function NotebookNotice({lang,notice,onOpen}:{lang:string;notice:ReturnType<typeof useNotebookNotice>;onOpen:()=>void}){
  const text=TEXT[lang==='en'?'en':'fr'];
  if(!notice.fresh)return null;
  return <button className="whisper-banner private notebook-notice" onClick={()=>{notice.clear();onOpen();}}>{text.notice} : {notice.fresh.title} · {text.open}</button>;
}

export function NotebookPanel({table,notice,others}:{table:Table;notice:ReturnType<typeof useNotebookNotice>;others:{ref:string;name:string}[]}){
  const text=TEXT[table.lang==='en'?'en':'fr'],lang=table.lang==='en'?'en':'fr',base=table.base+'/notebook',csrf=table.me!.csrf_token;
  const [scope,setScope]=useState<'mine'|'group'>('mine'),[kind,setKind]=useState<Kind|''>(''),[search,setSearch]=useState(''),[q,setQ]=useState('');
  const [page,setPage]=useState<Page|null>(null),[limit,setLimit]=useState(PAGE),[message,setMessage]=useState(''),[open,setOpen]=useState<string|null>(null);
  const [editing,setEditing]=useState<{entry?:Entry;kind:Kind;title:string;content:string}|null>(null);
  useEffect(()=>{const t=setTimeout(()=>setQ(search.trim()),300);return()=>clearTimeout(t);},[search]);
  const query=useCallback(()=>{
    const params=new URLSearchParams({scope,limit:String(limit)});
    if(q)params.set('q',q);
    if(kind)params.set('kind',kind);
    return api(base+'?'+params).then((value:Page)=>{setPage(value);setMessage('');}).catch(()=>setMessage(text.failed));
  },[base,scope,kind,q,limit,text.failed]);
  useEffect(()=>{query();},[query,notice.count]);
  // The previous note being written survives a cut-off: the server keeps it as a draft (docs/notebook.md).
  useEffect(()=>{
    api(base+'/drafts').then(value=>{const mine=(value?.items||[]).find((d:any)=>!d.entry_id);if(mine&&(mine.title||mine.content))setEditing(old=>old||{kind:mine.kind,title:mine.title,content:mine.content});}).catch(()=>{});
  },[base]);
  const [ink,setInk]=useState<'normal'|'light'>('normal'),[exporting,setExporting]=useState(false);
  // The file is built by rpg-characters from this player's own book; it only passes through the browser's memory.
  const exportPdf=async()=>{
    setExporting(true);
    try{
      const response=await fetch(`${base}/pdf?${new URLSearchParams({lang,ink})}`,{credentials:'same-origin'});
      if(!response.ok)throw new Error('export');
      const name=/filename="([^"]+)"/.exec(response.headers.get('Content-Disposition')||'')?.[1]||'notebook.pdf';
      const url=URL.createObjectURL(await response.blob()),link=document.createElement('a');
      link.href=url;link.download=name;document.body.appendChild(link);link.click();link.remove();
      setTimeout(()=>URL.revokeObjectURL(url),10000);setMessage('');
    }catch{setMessage(text.exportFailed);}finally{setExporting(false);}
  };
  const act=async(run:()=>Promise<unknown>)=>{try{await run();setMessage('');await query();return true;}catch(error){const status=(error as {status?:number}).status;setMessage(status===409?text.conflict:text.failed);if(status===409)await query();return false;}};
  const change=(entry:Entry,body:Record<string,unknown>)=>act(()=>api(`${base}/${entry.id.replace('notebook-entry/','')}`,{method:'PATCH',body:JSON.stringify({expected_version:entry.version,...body})},csrf));
  const remove=(entry:Entry)=>{if(!window.confirm(text.removeAsk))return;act(()=>api(`${base}/${entry.id.replace('notebook-entry/','')}?expected_version=${entry.version}`,{method:'DELETE'},csrf));};
  return <section className="panel notebook" aria-label={text.title}>
    <h2>{text.title}</h2>
    <div className="notebook-scope" role="group" aria-label={text.title}>
      {(['mine','group'] as const).map(key=><button key={key} className={'secondary'+(scope===key?' current':'')} aria-pressed={scope===key} onClick={()=>{setScope(key);setLimit(PAGE);}}>{key==='mine'?text.mine:text.group}</button>)}
      <button className="notebook-new" onClick={()=>setEditing({kind:'note',title:'',content:''})}>＋ {text.write}</button>
    </div>
    <input type="search" className="notebook-search" value={search} placeholder={text.search} aria-label={text.search} maxLength={200} onChange={e=>setSearch(e.target.value)}/>
    <div className="notebook-kinds" role="group">
      {(['',...KINDS] as const).map(key=><button key={key||'all'} className={'quiet small'+(kind===key?' current':'')} aria-pressed={kind===key} onClick={()=>{setKind(key);setLimit(PAGE);}}>{key?text.kinds[key]:text.all}</button>)}
    </div>
    <div className="notebook-export controls">
      <label className="inline"><span className="sr-only">{text.inkLabel}</span><select value={ink} aria-label={text.inkLabel} onChange={e=>setInk(e.target.value as 'normal'|'light')}>
        <option value="normal">{text.inkNormal}</option><option value="light">{text.inkLight}</option></select></label>
      <button className="secondary" disabled={exporting} onClick={exportPdf}>📄 {text.exportPdf}</button>
    </div>
    {message&&<p className="notice" role="alert">{message}</p>}
    {editing&&<Editor key={editing.entry?.id||'new'} table={table} text={text} lang={lang} value={editing} onClose={()=>setEditing(null)} onSaved={()=>{setEditing(null);query();}}/>}
    {page&&!page.items.length&&<p className="muted">{q||kind?text.noMatch:text.empty}</p>}
    <ul className="list notebook-list">{page?.items.map(entry=>{
      const shown=open===entry.id;
      return <li key={entry.id} className={'notebook-entry kind-'+entry.kind+(entry.mine?'':' theirs')}>
        <button className="quiet entry-head" aria-expanded={shown} onClick={()=>setOpen(shown?null:entry.id)}><strong>{entry.title}</strong><small>{text.kinds[entry.kind]} · {origin(entry,text)}</small></button>
        {shown&&<div className="entry-body"><p className="entry-text">{entry.content||'—'}</p>
          {entry.mine&&<div className="controls">
            {entry.source==='player'&&<button className="secondary small" onClick={()=>setEditing({entry,kind:entry.kind,title:entry.title,content:entry.content})}>{text.edit}</button>}
            {entry.visibility!=='group'&&<button className="secondary small" onClick={()=>change(entry,{visibility:'group',shared_with:null})}>{text.shareGroup}</button>}
            {others.length>0&&<label className="inline"><span className="sr-only">{text.sharePlayer}</span><select value="" aria-label={text.sharePlayer} onChange={e=>e.target.value&&change(entry,{visibility:'player',shared_with:e.target.value})}>
              <option value="">{text.sharePlayer}</option>{others.map(o=><option key={o.ref} value={o.ref}>{o.name}</option>)}</select></label>}
            {entry.visibility!=='private'&&<button className="secondary small" onClick={()=>change(entry,{visibility:'private',shared_with:null})}>{text.keep}</button>}
            <button className="quiet small danger" onClick={()=>remove(entry)}>{text.remove}</button>
          </div>}</div>}
      </li>;})}</ul>
    {page&&page.total>page.items.length&&<button className="secondary" onClick={()=>setLimit(n=>n+PAGE)}>{text.more}</button>}
  </section>;
}

function origin(entry:Entry,text:typeof TEXT.fr){
  if(!entry.mine)return text.fromPlayer;
  const shared=entry.visibility==='group'?text.groupShared:entry.visibility==='player'?text.playerShared:null;
  const from=entry.source==='gm'?text.fromGm:entry.source==='automatic'?text.automatic:null;
  return [from,shared||(from?null:text.private)].filter(Boolean).join(' · ');
}

/** Écrire ou dicter : le brouillon part au serveur dès qu'on s'arrête (CJ-6), la note n'existe qu'à « Enregistrer ». */
function Editor({table,text,lang,value,onClose,onSaved}:{table:Table;text:typeof TEXT.fr;lang:'fr'|'en';value:{entry?:Entry;kind:Kind;title:string;content:string};onClose:()=>void;onSaved:()=>void}){
  const base=table.base+'/notebook',csrf=table.me!.csrf_token,entry=value.entry;
  const [kind,setKind]=useState<Kind>(value.kind),[title,setTitle]=useState(value.title),[content,setContent]=useState(value.content);
  const [state,setState]=useState<'idle'|'saving'|'saved'|'failed'>('idle'),[busy,setBusy]=useState(false),[listening,setListening]=useState(false),[failed,setFailed]=useState(false);
  const operation=useRef(op()),changed=useRef(false),listener=useRef<Voice|null>(null),Speech=recognition();
  const draft=entry?{entry_id:entry.id}:{};
  useEffect(()=>{
    if(!changed.current)return;
    setState('saving');
    const timer=setTimeout(()=>{api(base+'/drafts',{method:'PUT',body:JSON.stringify({...draft,kind,title,content})},csrf).then(()=>setState('saved')).catch(()=>setState('failed'));},700);
    return()=>clearTimeout(timer);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  },[kind,title,content]);
  useEffect(()=>()=>listener.current?.stop(),[]);
  const edit=<T,>(set:(v:T)=>void)=>(v:T)=>{changed.current=true;set(v);};
  const dictate=()=>{
    if(!Speech)return;
    if(listening){listener.current?.stop();return;}
    const voice=new Speech();voice.lang=lang==='en'?'en-US':'fr-FR';voice.continuous=true;voice.interimResults=false;
    voice.onresult=e=>{let said='';for(let i=e.resultIndex;i<e.results.length;i++)if(e.results[i].isFinal)said+=e.results[i][0].transcript;if(said){changed.current=true;setContent(old=>(old&&!/\s$/.test(old)?old+' ':old)+said.trim());}};
    voice.onend=()=>setListening(false);voice.onerror=()=>setListening(false);
    listener.current=voice;setListening(true);voice.start();
  };
  const save=async(event:React.FormEvent)=>{
    event.preventDefault();setBusy(true);setFailed(false);
    try{
      if(entry)await api(`${base}/${entry.id.replace('notebook-entry/','')}`,{method:'PATCH',body:JSON.stringify({expected_version:entry.version,kind,title,content,from_draft:true})},csrf);
      else await api(base,{method:'POST',body:JSON.stringify({operation_id:operation.current,kind,title,content,from_draft:true})},csrf);
      onSaved();
    }catch{setFailed(true);setBusy(false);}
  };
  const discard=()=>{api(base+'/drafts'+(entry?'?entry_id='+encodeURIComponent(entry.id):''),{method:'DELETE'},csrf).catch(()=>{});onClose();};
  return <form className="notebook-editor" onSubmit={save} aria-label={entry?text.edit:text.write}>
    <label>{text.noteTitle}<input value={title} maxLength={200} required onChange={e=>edit(setTitle)(e.target.value)}/></label>
    <label><span className="sr-only">{text.title}</span><select value={kind} onChange={e=>edit(setKind)(e.target.value as Kind)}>{KINDS.filter(k=>k!=='document'||entry?.kind==='document').map(k=><option key={k} value={k}>{text.kinds[k]}</option>)}</select></label>
    <label>{text.noteText}<textarea rows={6} maxLength={20000} value={content} lang={lang} autoCapitalize="sentences" enterKeyHint="enter" onChange={e=>edit(setContent)(e.target.value)}/></label>
    <div className="controls">
      {Speech&&<button type="button" className="secondary" aria-pressed={listening} onClick={dictate}>{listening?text.stop:text.dictate}</button>}
      <button disabled={busy||!title.trim()}>{text.save}</button><button type="button" className="quiet" onClick={discard}>{text.cancel}</button>
    </div>
    {!Speech&&<p className="muted small">{text.dictateHint}</p>}
    <p className="muted small" role="status" aria-live="polite">{state==='saving'?text.draftSaving:state==='saved'?text.draftSaved:state==='failed'?text.draftFailed:''}</p>
    {failed&&<p className="notice" role="alert">{text.failed}</p>}
  </form>;
}
