/** Small building blocks shared by the player, GM and TV screens. */
import {useEffect,useRef,useState} from 'react';
import {GameEvent,visibleGameEvents} from './GameEvent';
import {MODES,label} from '../modes';
import type {Character,Event,Mode,Snapshot,Token} from '../types';
import type {Table} from '../hooks/useTable';
import {messages} from '../hooks/useTable';

export function ModePill({mode}:{mode:Mode}){
  return <span className={'mode-pill '+mode} role="status" aria-live="polite"><b>{MODES[mode].label}</b> · {MODES[mode].hint}</span>;
}

export function Notice({table}:{table:Table}){
  const status=table.error||table.game.error;
  if(!status)return null;
  return <div className="notice" role="alert">{messages[status]||'Action refusée. Vérifiez vos choix ou réessayez.'}<button className="quiet" onClick={()=>{table.setError('');table.game.setError('');}}>Fermer</button></div>;
}

export function HpBar({character,compact=false}:{character:Character;compact?:boolean}){
  const hp=character.hp,max=hp?.max||0,current=hp?.current??null;
  const ratio=max&&current!==null?Math.max(0,Math.min(1,current/max)):0;
  return <div className={'hp'+(compact?' compact':'')}>
    <div className="hp-head"><strong>{character.name||'Personnage'}</strong><span>{current===null?'PV ?':`${current}${hp?.temp?` (+${hp.temp})`:''} / ${max||'?'} PV`}</span></div>
    <div className="hp-track" role="meter" aria-label={`Points de vie de ${character.name||'personnage'}`} aria-valuemin={0} aria-valuemax={max||1} aria-valuenow={current??0}><i style={{width:`${ratio*100}%`}} className={ratio<.3?'low':ratio<.6?'mid':''}/></div>
    {!compact&&Boolean(character.conditions?.length)&&<p className="conditions">{character.conditions!.map(c=>c.split('/').at(-1)).join(' · ')}</p>}
  </div>;
}

export function PartyBar({table,compact=false}:{table:Table;compact?:boolean}){
  const characters=table.party?.characters.filter(c=>!c.unavailable)||[];
  if(!characters.length)return <p className="muted">Les fiches du groupe se chargent…</p>;
  return <div className="party">{characters.map(c=><HpBar key={c.ref} character={c} compact={compact}/>)}</div>;
}

export function tokenName(snapshot:Snapshot,id:string|null,lang:'en'|'fr'='fr'){
  const token=snapshot.tokens.find(t=>t.id===id);
  return token?label(token.name,lang):'Combattant caché';
}

export function Initiative({snapshot,party,gm=false}:{snapshot:Snapshot;party?:Table['party'];gm?:boolean}){
  if(!snapshot.combat)return <p className="muted">Le MJ n’a pas encore lancé l’initiative.</p>;
  const tokens=new Map<string,Token>(snapshot.tokens.map(t=>[t.id,t]));
  return <ol className="initiative" aria-label="Ordre d’initiative">{snapshot.combat.order.map(entry=>{
    const token=tokens.get(entry.token_id),pc=entry.source_ref.startsWith('characters:');
    const npc=party?.npcs.find(n=>n.token_id===entry.token_id);
    return <li key={entry.token_id} className={(entry.token_id===snapshot.combat!.active_token_id?'active ':'')+(token?.visibility==='gm'?'hidden':'')}>
      <span className="score">{entry.initiative}</span>
      <span className="who"><strong>{token?label(token.name):'?'}</strong><small>{pc?'Personnage joueur':'Ennemi / PNJ'}{token?.visibility==='gm'?' · caché':''}</small>
        {gm&&npc?.stats&&<small className="stats">{Object.entries(npc.stats).slice(0,4).map(([k,v])=>`${k.replaceAll('_',' ')} ${typeof v==='object'?JSON.stringify(v):v}`).join(' · ')}</small>}</span>
      {entry.token_id===snapshot.combat!.active_token_id&&<span className="turn">Joue</span>}
    </li>;})}</ol>;
}

/** Party position over the grid, with fog; never shows the map image itself. */
export function MiniMap({snapshot}:{snapshot:Snapshot}){
  const {width,height}=snapshot.map;
  const pcs=snapshot.tokens.filter(t=>t.source_ref.startsWith('characters:'));
  return <svg className="minimap" viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Position du groupe sur la carte">
    <rect width={width} height={height} className="ground"/>
    {snapshot.fog.enabled&&<><rect width={width} height={height} className="fogged"/>{snapshot.fog.revealed.map((r,i)=><rect key={i} x={r.x} y={r.y} width={r.w} height={r.h} className="ground"/>)}</>}
    {pcs.map(t=><circle key={t.id} cx={t.x+t.size/2} cy={t.y+t.size/2} r={Math.max(.6,t.size/2)} className="pc"/>)}
  </svg>;
}

export const lastNarration=(events:Event[])=>{
  for(let i=events.length-1;i>=0;i--){const e=events[i];if(e.type==='narration.published')return e.payload.text as string;if(e.type==='agent.narration')return e.payload.data?.text as string;}
  return '';
};

/** Story feed and chat. Private messages (violet) go to the GM, or from the GM to one player. */
export function Feed({table,title='Le fil de l’aventure',recipients=[],readonly=false}:{table:Table;title?:string;recipients?:{subject:string;label:string}[];readonly?:boolean}){
  const {game,me,context}=table;
  const [text,setText]=useState(''),[to,setTo]=useState('');
  const gm=context?.role==='gm';
  const list=useRef<HTMLDivElement|null>(null),input=useRef<HTMLTextAreaElement|null>(null);
  const reply=gm?undefined:()=>{setTo('gm');input.current?.focus();};
  const events=game.events.filter(e=>visibleGameEvents.has(e.type));
  useEffect(()=>{list.current?.scrollTo({top:list.current.scrollHeight});},[events.length]);
  const send=(event:React.FormEvent)=>{event.preventDefault();if(game.send('chat.send',{operation_id:crypto.randomUUID(),text,...(to?{to}:{})}))setText('');};
  return <section className="panel story"><div className="section-title"><h2>{title}</h2><span>Messages et dés</span></div>
    <div className="events" ref={list} aria-live="polite" aria-label={title}>{events.map(e=><GameEvent key={e.event_id||e.seq} event={e} subject={me!.subject} onReply={reply}/>)}{!events.length&&<p className="muted">Le premier chapitre reste à écrire.</p>}</div>
    {!readonly&&<form onSubmit={send} className={to?'private-form':''}>
      <label>{to?'🔒 Message privé':'Votre message'}<textarea ref={input} value={text} onChange={e=>setText(e.target.value)} maxLength={2000} required rows={2} placeholder={gm?'Parlez à la table…':'Que dites-vous ?'}/></label>
      <div className="controls">
        {gm?<label className="inline">Destinataire<select value={to} onChange={e=>setTo(e.target.value)}><option value="">Toute la table</option>{recipients.map(r=><option key={r.subject} value={r.subject}>{r.label} (privé)</option>)}</select></label>
          :<label className="check private-toggle"><input type="checkbox" checked={to==='gm'} onChange={e=>setTo(e.target.checked?'gm':'')}/>Au MJ seulement</label>}
        <button disabled={!game.connected||!text.trim()}>{to?'Envoyer en privé':'Envoyer'}</button>
      </div>
    </form>}
  </section>;
}
