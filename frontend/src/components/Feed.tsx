/** Story feed and chat of the session.
 *
 * Durable party channels (NAS): # Aventure (story, actions, words) and # Hors-jeu (never reaches the AI GM),
 * paginated history, online members, and a retry-safe send that keeps the exact operation after a lost receipt.
 * Private messages (lot 5, violet): a player writes to the GM only, a GM to one player; only the author,
 * the recipient and the GMs ever receive them (server-side projection).
 */
import {useEffect,useRef,useState} from 'react';
import {keptScope,useKept} from '../hooks/useKept';
import {api} from '../api';
import {GameEvent,visibleGameEvents} from './GameEvent';
import type {Event} from '../types';
import type {Table} from '../hooks/useTable';
import type {AiAction} from '../hooks/useAiAction';
import {HeardCheck,MicButton,dictationText,useDirectSend} from './Dictation';

type Channel='adventure'|'ooc';
type Body={operation_id:string;text:string;channel:Channel;to?:string;document_title?:string};
const merge=(events:Event[])=>[...new Map(events.filter(e=>e.event_id).map(e=>[e.event_id,e])).values()].sort((a,b)=>(a.seq||0)-(b.seq||0));
const channelOf=(event:Event):Channel=>event.type==='chat.message'&&event.payload?.channel==='ooc'?'ooc':'adventure';

export function Feed({table,title='Le fil de l’aventure',recipients=[],readonly=false,names={},action,writeToGm=0,onWriteToGm}:{table:Table;title?:string;recipients?:{subject:string;label:string}[];readonly?:boolean;names?:Record<string,string>;action?:AiAction;writeToGm?:number;onWriteToGm?:()=>void}){
  const {game,me,context,base,lang}=table;
  const gm=context?.role==='gm';
  // ART-8 : canal et brouillons gardés pour cette partie (retour d'une autre partie).
  const [channel,setChannel]=useKept<Channel>(keptScope(table),'feed.channel','adventure',value=>value==='adventure'||value==='ooc'),[drafts,setDrafts]=useKept<Record<Channel,string>>(keptScope(table),'feed.drafts',{adventure:'',ooc:''},value=>typeof value==='object'&&value!==null),[to,setTo]=useState(''),[sending,setSending]=useState(false),[document,setDocument]=useState(false),[documentTitle,setDocumentTitle]=useState('');
  const [history,setHistory]=useState<Record<Channel,Event[]>>({adventure:[],ooc:[]});
  const [cursors,setCursors]=useState<Record<Channel,number|null>>({adventure:null,ooc:null}),[loading,setLoading]=useState(false),[historyError,setHistoryError]=useState(false);
  const [unread,setUnread]=useState<Record<Channel,number>>({adventure:0,ooc:0});
  const pending=useRef<Body|null>(null),inFlight=useRef(false),feed=useRef<HTMLDivElement|null>(null),input=useRef<HTMLTextAreaElement|null>(null),observed=useRef(new Set<string>()),stick=useRef(true);
  const text=drafts[channel];
  const edit=(value:string)=>setDrafts(old=>({...old,[channel]:value}));
  // Whispers live in the story channel only.
  const recipient=channel==='adventure'?to:'';
  // Carnet du joueur (CJ-4): the human GM hands a private message over as a document, kept in the player's notebook.
  const handing=gm&&document&&Boolean(recipient)&&recipient!=='gm';
  useEffect(()=>{let stopped=false;setLoading(true);setHistoryError(false);
    api(base+'/chat?channel='+channel).then(page=>{if(stopped)return;setHistory(old=>({...old,[channel]:merge([...(page?.items||[]),...old[channel]])}));setCursors(old=>({...old,[channel]:page?.next_before_seq??null}));}).catch(()=>{if(!stopped)setHistoryError(true);}).finally(()=>{if(!stopped)setLoading(false);});
    setUnread(old=>({...old,[channel]:0}));stick.current=true;
    return()=>{stopped=true;};
  },[base,channel]);
  useEffect(()=>{const counts={adventure:0,ooc:0};for(const event of game.events){if(!event.event_id||observed.current.has(event.event_id))continue;observed.current.add(event.event_id);if(observed.current.size>3000)observed.current.delete(observed.current.values().next().value!);if(event.type==='chat.message'){const target=channelOf(event);if(target!==channel)counts[target]++;}}
    if(counts.adventure||counts.ooc)setUnread(old=>({adventure:old.adventure+counts.adventure,ooc:old.ooc+counts.ooc}));
  },[game.events,channel]);
  // An accepted action found again after a lost receipt clears its unchanged draft.
  useEffect(()=>{const value=action?.accepted;if(value)setDrafts(old=>old.adventure===value.text?{...old,adventure:''}:old);},[action?.accepted?.n]);
  const items=merge([...history[channel],...game.events.filter(event=>visibleGameEvents.has(event.type)&&(channel==='ooc'?channelOf(event)==='ooc':channelOf(event)!=='ooc'))]);
  const last=items.at(-1)?.event_id;
  useEffect(()=>{if(stick.current&&feed.current)feed.current.scrollTop=feed.current.scrollHeight;},[last,channel]);
  const older=async()=>{const before=cursors[channel];if(!before||loading)return;setLoading(true);setHistoryError(false);stick.current=false;try{const page=await api(base+'/chat?channel='+channel+'&before_seq='+before);setHistory(old=>({...old,[channel]:merge([...(page?.items||[]),...old[channel]])}));setCursors(old=>({...old,[channel]:page?.next_before_seq??null}));}catch{setHistoryError(true);}finally{setLoading(false);}};
  /** Envoie `value` comme message de la partie ; vrai si le serveur l'a reçu. Le texte dicté prend ce même chemin (SV-1). */
  const post=async(value:string):Promise<boolean>=>{if(!me||inFlight.current||(!value.trim()&&!pending.current))return false;
    // A lost HTTP response keeps the exact operation, text, channel and recipient for a safe retry.
    const body=pending.current||(pending.current={operation_id:crypto.randomUUID(),text:value,channel,...(recipient?{to:recipient}:{}),...(handing?{document_title:documentTitle.trim()}:{})});inFlight.current=true;setSending(true);
    try{await api(base+'/chat',{method:'POST',body:JSON.stringify(body)},me.csrf_token);pending.current=null;setDrafts(old=>old[body.channel]===body.text?{...old,[body.channel]:''}:old);if(body.document_title){setDocument(false);setDocumentTitle('');}
      // Read the durable receipt's conversation even if WS delivery was interrupted.
      const page=await api(base+'/chat?channel='+body.channel);setHistory(old=>({...old,[body.channel]:merge([...old[body.channel],...(page?.items||[])])}));stick.current=true;
      return true;
    }catch(error){const status=(error as {status?:number}).status;if(status&&status>=400&&status<500&&status!==429)pending.current=null;table.setError((error as Error).message);return false;}finally{inFlight.current=false;setSending(false);}
  };
  const send=async(event:React.FormEvent)=>{event.preventDefault();await post(text);};
  // Saisie vocale (SV-1, SV-7) : la phrase dictée part comme un message écrit, par le même chemin que le bouton d'envoi du salon.
  const aiRoute=Boolean(action&&channel==='adventure'&&!recipient&&context?.gm_type==='ai'&&context.character_ref);
  const deliver=(value:string)=>aiRoute?action!.submit(value):post(value);
  const [heard,setHeard]=useState<string|null>(null),[direct,setDirect]=useDirectSend(me?.subject);
  const dictated=(value:string)=>{if(direct&&!handing){setHeard(null);void deliver(value).then(sent=>{if(!sent)setHeard(value);});}else setHeard(value);};
  const words=dictationText(lang);
  const reply=gm||readonly?undefined:()=>{setChannel('adventure');setTo('gm');input.current?.focus();};
  // Chat vocal, lot 3 : ce qui a été dit au MJ IA n'a pas pu être retranscrit, le joueur l'écrit en privé au MJ.
  useEffect(()=>{if(!writeToGm||!reply)return;reply();input.current?.scrollIntoView({block:'center'});onWriteToGm?.();},[writeToGm]);
  const pendingElsewhere=pending.current!==null&&pending.current.channel!==channel;
  const nameOf=(event:Event)=>{const actor=event.payload.actor_sub;const person=context?.participants.find(item=>item.subject===actor);
    return actor===me?.subject?'Vous':names[event.payload.character_ref||person?.character_ref||'']||(event.payload.author_role==='gm'||person?.role==='gm'?'Maître de jeu':'Compagnon');};
  return <section className="panel story party-chat" aria-label="Chat de la partie"><div className="section-title"><h2>{title}</h2><span>{game.connected?'Discussion en direct':'Reconnexion…'}</span></div>
    <nav className="chat-channels" aria-label="Salons de discussion">{(['adventure','ooc'] as Channel[]).map(value=><button type="button" key={value} className={channel===value?'selected':'quiet'} aria-pressed={channel===value} onClick={()=>setChannel(value)}># {value==='adventure'?'Aventure':'Hors-jeu'}{unread[value]>0&&<span className="unread">{unread[value]}</span>}</button>)}</nav>
    <p className="chat-description">{channel==='adventure'?'Le récit, les actions et les paroles de votre groupe et du MJ.':'Pour discuter entre joueurs et MJ, en dehors du récit. Ces messages ne sollicitent pas le MJ IA.'}</p>
    <div className="chat-members" aria-label="Participants au chat">{(context?.participants||[]).map((person,index)=><span className="tag" key={person.subject}><i className={game.online.includes(person.subject)?'online-dot':'offline-dot'}/>{person.subject===me?.subject?'Vous':names[person.character_ref||'']||(person.role==='gm'?'MJ':'Joueur '+(index+1))}{person.role==='gm'?' · MJ':''}</span>)}</div>
    <div ref={feed} className="events" role="log" aria-live="polite" aria-relevant="additions" aria-label={channel==='adventure'?'Fil de l’aventure':'Fil hors-jeu'} onScroll={()=>{const el=feed.current;if(el)stick.current=el.scrollHeight-el.scrollTop-el.clientHeight<65;}}>
      {cursors[channel]!==null&&<button type="button" className="quiet" disabled={loading} onClick={older}>Messages précédents</button>}{loading&&<p role="status">Chargement des messages…</p>}{historyError&&<p role="alert">L’historique est indisponible. Changez de salon pour réessayer.</p>}
      {items.map(event=>{const actor=event.payload.actor_sub,lead=event.payload.author_role==='gm'||context?.participants.find(item=>item.subject===actor)?.role==='gm';
        // Private lines keep the violet lot 5 rendering (audience label, reply button).
        if(event.type==='chat.message'&&event.payload.to)return <div key={event.event_id}><GameEvent event={event} subject={me!.subject} onReply={reply}/></div>;
        return <div key={event.event_id}>{event.type==='chat.message'||event.type==='action.queued'?<article className={'event chat-message '+(actor===me?.subject?'own':'')}><div className="message-heading"><strong>{nameOf(event)}</strong>{lead&&<span className="role-badge">MJ</span>}{event.created_at&&<time dateTime={event.created_at}>{new Date(event.created_at).toLocaleTimeString('fr-FR',{hour:'2-digit',minute:'2-digit'})}</time>}</div><p>{event.payload.text}</p>{event.type==='action.queued'&&<small>Au MJ IA</small>}</article>:<GameEvent event={event} subject={me!.subject} host={gm} lang={table.lang} tone={context?.guided_tone} table={table}/>}</div>;})}
      {!items.length&&!loading&&<p className="muted">{channel==='adventure'?'Le premier chapitre reste à écrire.':'Commencez la discussion hors-jeu.'}</p>}
    </div>
    {!readonly&&<form onSubmit={send} className={recipient?'private-form':''}>
      <label>{recipient?'🔒 Message privé':'Votre message'}<textarea ref={input} data-written-input value={text} onChange={event=>edit(event.target.value)} maxLength={2000} required rows={2} placeholder={channel==='ooc'?'Discutez avec votre groupe…':gm?'Parlez à la table…':'Que dites-vous à vos compagnons ?'} disabled={sending||Boolean(pending.current)&&!pendingElsewhere} onKeyDown={event=>{if(event.key==='Enter'&&!event.shiftKey&&!event.nativeEvent.isComposing){event.preventDefault();event.currentTarget.form?.requestSubmit();}}}/></label>
      <small className="muted">Entrée pour envoyer · Maj + Entrée pour une nouvelle ligne</small>
      <div className="controls">
        {channel==='adventure'&&(gm?<label className="inline">Destinataire<select value={to} onChange={e=>setTo(e.target.value)}><option value="">Toute la table</option>{recipients.map(r=><option key={r.subject} value={r.subject}>{r.label} (privé)</option>)}</select></label>
          :<label className="check private-toggle"><input type="checkbox" checked={to==='gm'} onChange={e=>setTo(e.target.checked?'gm':'')}/>Au MJ seulement</label>)}
        <MicButton table={table} onText={dictated} disabled={!game.connected||sending||pendingElsewhere||Boolean(pending.current)||Boolean(action?.pending)}/>
        <label className="check direct-toggle"><input type="checkbox" checked={direct} onChange={e=>setDirect(e.target.checked)}/>{words.direct}</label>
        {gm&&recipient&&recipient!=='gm'&&<><label className="check document-toggle"><input type="checkbox" checked={document} onChange={e=>setDocument(e.target.checked)}/>Remettre comme document</label>
          {document&&<label className="inline">Titre du document<input value={documentTitle} maxLength={200} required onChange={e=>setDocumentTitle(e.target.value)}/></label>}</>}
        <button disabled={!game.connected||sending||pendingElsewhere||(!text.trim()&&!pending.current)||(handing&&!documentTitle.trim()&&!pending.current)}>{pending.current&&!pendingElsewhere?'Réessayer ce message':recipient?'Envoyer en privé':'Envoyer le message'}</button>
        {action&&channel==='adventure'&&!recipient&&context?.gm_type==='ai'&&context.character_ref&&<button type="button" className="secondary" disabled={action.disabled||(!text.trim()&&!action.retry)||sending||Boolean(pending.current)} onClick={async()=>{if(await action.submit(text))setDrafts(old=>({...old,adventure:''}));}}>{action.retry?'Reprendre l’envoi de cette action':'Agir avec le MJ IA'}</button>}
      </div>
      {heard!==null&&<HeardCheck lang={lang} value={heard} onChange={setHeard} busy={sending||Boolean(action?.busy)} label={aiRoute?'Agir avec le MJ IA':undefined} onCancel={()=>setHeard(null)} onSend={()=>void deliver(heard).then(sent=>{if(sent)setHeard(null);})}/>}
      {pendingElsewhere&&<p role="status">Un message attend sa confirmation dans l’autre salon. Revenez à ce salon pour réessayer.</p>}
    </form>}
    {action?.pending&&<aside role="status"><p>{['uncertain','indeterminate'].includes(action.status)?'Le résultat de votre action doit être vérifié. Elle ne sera pas rejouée.':'Votre action est en cours. La réponse du MJ arrivera ici.'}</p>{['uncertain','indeterminate'].includes(action.status)&&<button disabled={action.busy} onClick={action.reconcile}>Vérifier le tour en cours</button>}</aside>}
  </section>;
}
