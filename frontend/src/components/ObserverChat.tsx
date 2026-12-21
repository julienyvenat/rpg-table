/** Chat des observateurs (CDC Rôle observateur, OB-8, OB-9) : un canal à part, que seuls les observateurs admis écrivent et
 *  lisent pendant la séance ; les joueurs et le MJ peuvent le relire quand elle est terminée. Jamais le chat de la table. */
import {useEffect,useMemo,useRef,useState} from 'react';
import {api} from '../api';
import {op} from '../modes';
import type {Table} from '../hooks/useTable';
import type {Event} from '../types';

const NONE:Event[]=[];
type Line={event_id:string;seq:number;created_at:string;actor_sub:string;text:string};
const T={
  fr:{title:'Chat des observateurs',note:'Seuls les observateurs le voient pendant la partie. Les joueurs pourront le lire quand la séance sera terminée.',
    placeholder:'Écrire aux autres observateurs',send:'Envoyer',you:'Vous',other:'Un observateur',empty:'Aucun message pour l’instant.',
    ended:'La séance est terminée : ce chat n’accepte plus de message.',problem:'Le chat des observateurs est momentanément indisponible.',
    read:'Lire le chat des observateurs',hide:'Masquer le chat des observateurs',readNote:'Écrit par les observateurs pendant la séance, en lecture seule.'},
  en:{title:'Observers’ chat',note:'Only the observers see it during the game. Players will be able to read it once the session has ended.',
    placeholder:'Write to the other observers',send:'Send',you:'You',other:'An observer',empty:'No message yet.',
    ended:'The session has ended: this chat takes no more messages.',problem:'The observers’ chat is temporarily unavailable.',
    read:'Read the observers’ chat',hide:'Hide the observers’ chat',readNote:'Written by the observers during the session, read only.'}};

function useLines(table:Table,live:boolean){
  const [past,setPast]=useState<Line[]>([]),[problem,setProblem]=useState(false);
  useEffect(()=>{let active=true;api(table.base+'/observer-chat?limit=200').then(page=>{if(active){setPast(Array.isArray(page?.items)?page.items:[]);setProblem(false);}}).catch(()=>{if(active)setProblem(true);});return()=>{active=false;};},[table.base]);
  const events=live?table.game.events:NONE;
  // L'historique lu en REST et les lignes reçues en direct (ou rejouées à la reprise) : une ligne par `event_id`.
  const lines=useMemo(()=>{
    const byId=new Map<string,Line>();
    for(const line of past)byId.set(line.event_id,line);
    for(const event of events)if(event.type==='observer_chat.message'&&event.event_id)byId.set(event.event_id,{event_id:event.event_id,seq:event.seq||0,created_at:event.created_at||'',actor_sub:event.payload.actor_sub,text:event.payload.text});
    return [...byId.values()].sort((a,b)=>a.seq-b.seq);
  },[past,events]);
  return {lines,problem};
}

function Lines({lines,mine,lang}:{lines:Line[];mine?:string;lang:'fr'|'en'}){
  const t=T[lang],end=useRef<HTMLLIElement>(null);
  useEffect(()=>{end.current?.scrollIntoView?.({block:'nearest'});},[lines.length]);
  if(!lines.length)return <p className="muted">{t.empty}</p>;
  return <ol className="observer-lines">{lines.map(line=><li key={line.event_id} className={line.actor_sub===mine?'mine':''}><b>{line.actor_sub===mine?t.you:t.other}</b> <span>{line.text}</span></li>)}<li ref={end} aria-hidden="true"/></ol>;
}

/** Vue de l'observateur : l'historique de son chat, les lignes en direct, et un champ pour écrire aux autres observateurs. */
export function ObserverChat({table}:{table:Table}){
  const {lang,game,me}=table,t=T[lang],{lines,problem}=useLines(table,true);
  const [text,setText]=useState('');
  const ended=table.context?.session_state!=='running';
  const submit=(event:React.FormEvent)=>{event.preventDefault();const value=text.trim();if(!value||ended)return;if(game.send('observer_chat.send',{operation_id:op(),text:value}))setText('');};
  return <section className="observer-chat" aria-label={t.title}>
    <h2>{t.title}</h2><p className="muted small">{t.note}</p>
    {problem&&<p role="alert">{t.problem}</p>}
    <Lines lines={lines} mine={me?.subject} lang={lang}/>
    {ended?<p className="muted" role="status">{t.ended}</p>:<form onSubmit={submit}><input value={text} maxLength={2000} onChange={e=>setText(e.target.value)} placeholder={t.placeholder} aria-label={t.placeholder}/><button disabled={!text.trim()}>{t.send}</button></form>}
  </section>;
}

/** Récapitulatif de la séance, joueurs et MJ (OB-9) : le bouton n'existe que si la séance est terminée et que des
 *  observateurs ont écrit (`observer_chat_readable`, dit par la table) ; le chat est lu à l'ouverture, jamais avant. */
export function ObserverChatArchive({table}:{table:Table}){
  const {lang}=table,t=T[lang],[open,setOpen]=useState(false);
  if(!table.context?.observer_chat_readable)return null;
  return <section className="panel observer-archive"><button className="secondary" aria-expanded={open} onClick={()=>setOpen(!open)}>{open?t.hide:t.read}</button>
    {open&&<ArchiveLines table={table}/>}</section>;
}
function ArchiveLines({table}:{table:Table}){
  const {lines,problem}=useLines(table,false),t=T[table.lang];
  return <div><p className="muted small">{t.readNote}</p>{problem&&<p role="alert">{t.problem}</p>}<Lines lines={lines} lang={table.lang}/></div>;
}
