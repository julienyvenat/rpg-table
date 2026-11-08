/** Session-scoped public conversations. Only the explicit AI action uses the turn queue. */
import {useEffect,useRef,useState} from 'react';
import {api} from '../api';
import {GameEvent,visibleGameEvents} from './GameEvent';
import type {Context,Event,Me} from '../types';
type Channel='adventure'|'ooc';
type Body={operation_id:string;text:string;channel:Channel};
type Props={base:string;context:Context;me:Me;events:Event[];online:string[];connected:boolean;names:Record<string,string>;text:string;setText:(value:string)=>void;onError:(code:string)=>void;onAction:()=>void;actionDisabled:boolean;retryAction:boolean;pendingAction:boolean;pendingStatus:string;reconcile:()=>void;busy:boolean};
const merge=(events:Event[])=>[...new Map(events.filter(e=>e.event_id).map(e=>[e.event_id,e])).values()].sort((a,b)=>(a.seq||0)-(b.seq||0));
export function PartyChat(p:Props){
 const [channel,setChannel]=useState<Channel>('adventure'),[ooc,setOoc]=useState(''),[sending,setSending]=useState(false);
 const [history,setHistory]=useState<Record<Channel,Event[]>>({adventure:[],ooc:[]});
 const [cursors,setCursors]=useState<Record<Channel,number|null>>({adventure:null,ooc:null}),[loading,setLoading]=useState(false),[historyError,setHistoryError]=useState(false);
 const [unread,setUnread]=useState<Record<Channel,number>>({adventure:0,ooc:0});
 const pending=useRef<Body|null>(null),inFlight=useRef(false),feed=useRef<HTMLDivElement|null>(null),observed=useRef(new Set<string>()),stick=useRef(true);
 const text=channel==='adventure'?p.text:ooc;
 const edit=(value:string)=>channel==='adventure'?p.setText(value):setOoc(value);
 useEffect(()=>{let stopped=false;setLoading(true);setHistoryError(false);
  api(p.base+'/chat?channel='+channel).then(page=>{if(stopped)return;setHistory(old=>({...old,[channel]:merge([...page.items,...old[channel]])}));setCursors(old=>({...old,[channel]:page.next_before_seq}));}).catch(()=>{if(!stopped)setHistoryError(true);}).finally(()=>{if(!stopped)setLoading(false);});
  setUnread(old=>({...old,[channel]:0}));stick.current=true;
  return()=>{stopped=true;};
 },[p.base,channel]);
 useEffect(()=>{const counts={adventure:0,ooc:0};for(const event of p.events){if(!event.event_id||observed.current.has(event.event_id))continue;observed.current.add(event.event_id);if(observed.current.size>3000)observed.current.delete(observed.current.values().next().value!);if(event.type==='chat.message'){const target:Channel=event.payload.channel==='ooc'?'ooc':'adventure';if(target!==channel)counts[target]++;}}
  if(counts.adventure||counts.ooc)setUnread(old=>({adventure:old.adventure+counts.adventure,ooc:old.ooc+counts.ooc}));
 },[p.events,channel]);
 const items=merge([...history[channel],...p.events.filter(event=>visibleGameEvents.has(event.type)&&(channel==='ooc'?event.type==='chat.message'&&event.payload.channel==='ooc':event.type!=='chat.message'||event.payload.channel!=='ooc'))]);
 const last=items.at(-1)?.event_id;
 useEffect(()=>{if(stick.current&&feed.current)feed.current.scrollTop=feed.current.scrollHeight;},[last,channel]);
 const older=async()=>{const before=cursors[channel];if(!before||loading)return;setLoading(true);setHistoryError(false);stick.current=false;try{const page=await api(p.base+'/chat?channel='+channel+'&before_seq='+before);setHistory(old=>({...old,[channel]:merge([...page.items,...old[channel]])}));setCursors(old=>({...old,[channel]:page.next_before_seq}));}catch{setHistoryError(true);}finally{setLoading(false);}};
 const send=async(event:React.FormEvent)=>{event.preventDefault();if(inFlight.current||(!text.trim()&&!pending.current))return;
  // A lost HTTP response keeps the exact operation, text and channel for a safe retry.
  const body=pending.current||(pending.current={operation_id:crypto.randomUUID(),text,channel});inFlight.current=true;setSending(true);
  try{await api(p.base+'/chat',{method:'POST',body:JSON.stringify(body)},p.me.csrf_token);pending.current=null;if(body.channel==='adventure'){if(p.text===body.text)p.setText('');}else setOoc(current=>current===body.text?'':current);
   // Read the durable receipt's conversation even if WS delivery was interrupted.
   const page=await api(p.base+'/chat?channel='+body.channel);setHistory(old=>({...old,[body.channel]:merge([...old[body.channel],...page.items])}));stick.current=true;
  }catch(error){const status=(error as {status?:number}).status;if(status&&status>=400&&status<500&&status!==429)pending.current=null;p.onError((error as Error).message);}finally{inFlight.current=false;setSending(false);}
 };
 const pendingElsewhere=pending.current!==null&&pending.current.channel!==channel;
 return <section className="panel story party-chat" aria-label="Chat de la partie"><div className="section-title"><h2>Le fil de l’aventure</h2><span>{p.connected?'Discussion en direct':'Reconnexion…'}</span></div>
  <nav className="chat-channels" aria-label="Salons de discussion">{(['adventure','ooc'] as Channel[]).map(value=><button type="button" key={value} className={channel===value?'selected':'quiet'} aria-pressed={channel===value} onClick={()=>setChannel(value)}># {value==='adventure'?'Aventure':'Hors-jeu'}{unread[value]>0&&<span className="unread">{unread[value]}</span>}</button>)}</nav>
  <p className="chat-description">{channel==='adventure'?'Le récit, les actions et les paroles de votre groupe et du MJ.':'Pour discuter entre joueurs et MJ, en dehors du récit. Ces messages ne sollicitent pas le MJ IA.'}</p>
  <div className="chat-members" aria-label="Participants au chat">{p.context.participants.map((person,index)=><span className="tag" key={person.subject}><i className={p.online.includes(person.subject)?'online-dot':'offline-dot'}/>{person.subject===p.me.subject?'Vous':p.names[person.character_ref||'']||(person.role==='gm'?'MJ':'Joueur '+(index+1))}{person.role==='gm'?' · MJ':''}</span>)}</div>
  <div ref={feed} className="events" role="log" aria-live="polite" aria-relevant="additions" aria-label={channel==='adventure'?'Fil de l’aventure':'Fil hors-jeu'} onScroll={()=>{const el=feed.current;if(el)stick.current=el.scrollHeight-el.scrollTop-el.clientHeight<65;}}>
   {cursors[channel]!==null&&<button type="button" className="quiet" disabled={loading} onClick={older}>Messages précédents</button>}{loading&&<p role="status">Chargement des messages…</p>}{historyError&&<p role="alert">L’historique est indisponible. Changez de salon pour réessayer.</p>}
   {items.map(event=>{const actor=event.payload.actor_sub;const person=p.context.participants.find(item=>item.subject===actor);const name=actor===p.me.subject?'Vous':p.names[event.payload.character_ref||person?.character_ref||'']||(event.payload.author_role==='gm'||person?.role==='gm'?'Maître de jeu':'Compagnon');return <div key={event.event_id}>{event.type==='chat.message'||event.type==='action.queued'?<article className={'event chat-message '+(actor===p.me.subject?'own':'')}><div className="message-heading"><strong>{name}</strong>{(event.payload.author_role==='gm'||person?.role==='gm')&&<span className="role-badge">MJ</span>}{event.created_at&&<time dateTime={event.created_at}>{new Date(event.created_at).toLocaleTimeString('fr-FR',{hour:'2-digit',minute:'2-digit'})}</time>}</div><p>{event.payload.text}</p>{event.type==='action.queued'&&<small>Au MJ IA</small>}</article>:<GameEvent event={event} subject={p.me.subject}/>}</div>;})}
   {!items.length&&!loading&&<p className="muted">{channel==='adventure'?'Le premier chapitre reste à écrire.':'Commencez la discussion hors-jeu.'}</p>}
  </div>
  <form onSubmit={send}><label>Votre message<textarea value={text} onChange={event=>edit(event.target.value)} maxLength={2000} required rows={3} placeholder={channel==='adventure'?'Que dites-vous à vos compagnons ?':'Discutez avec votre groupe…'} disabled={sending||Boolean(pending.current)&&!pendingElsewhere} onKeyDown={event=>{if(event.key==='Enter'&&!event.shiftKey&&!event.nativeEvent.isComposing){event.preventDefault();event.currentTarget.form?.requestSubmit();}}}/></label><small className="muted">Entrée pour envoyer · Maj + Entrée pour une nouvelle ligne</small><div className="controls"><button disabled={!p.connected||sending||pendingElsewhere||(!text.trim()&&!pending.current)}>{pending.current&&!pendingElsewhere?'Réessayer ce message':'Envoyer le message'}</button>{channel==='adventure'&&p.context.gm_type==='ai'&&p.context.character_ref&&<button type="button" className="secondary" disabled={p.actionDisabled||sending||Boolean(pending.current)} onClick={p.onAction}>{p.retryAction?'Reprendre l’envoi de cette action':'Agir avec le MJ IA'}</button>}</div>{pendingElsewhere&&<p role="status">Un message attend sa confirmation dans l’autre salon. Revenez à ce salon pour réessayer.</p>}</form>
  {p.pendingAction&&<aside role="status"><p>{['uncertain','indeterminate'].includes(p.pendingStatus)?'Le résultat de votre action doit être vérifié. Elle ne sera pas rejouée.':'Votre action est en cours. La réponse du MJ arrivera ici.'}</p>{['uncertain','indeterminate'].includes(p.pendingStatus)&&<button disabled={p.busy} onClick={p.reconcile}>Vérifier le tour en cours</button>}</aside>}
 </section>;
}
