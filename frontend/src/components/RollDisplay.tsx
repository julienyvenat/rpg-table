/** Jets de la table à l'écran (CDC Jets en un clic, lot 4).
 *
 * `RollLine` (fil du récit, téléphone et MJ) : le détail du jet, l'icône du vrai dé ou du dé virtuel (JU-17) et la
 * correction d'une faute de frappe (JU-15) : son auteur tant que le tour n'est pas passé, le MJ toujours ; la table
 * tranche et refuse (`turn_passed`).
 * `TvRolls` (télé) : chaque jet public avec le chiffre du dé, le bonus et le total (JU-16). Les jets secrets n'arrivent
 * jamais jusqu'ici : le serveur ne les envoie pas à la télé.
 */
import {useEffect,useRef,useState} from 'react';
import {api} from '../api';
import {op} from '../modes';
import {impossible} from './RulesRolls';
import type {Event} from '../types';
import type {Table} from '../hooks/useTable';

const TEXT={
  fr:{real:'Vrai dé',virtual:'Dé virtuel',correct:'Corriger',typed:'Dé tapé',send:'Remplacer le résultat',cancel:'Annuler',corrected:'corrigé',
    by:{player:'par le joueur',gm:'par le MJ'},turn_passed:'Le tour est passé : seul le MJ peut corriger ce jet.',failed:'La correction n’a pas pu être enregistrée.',
    who:'Un joueur'},
  en:{real:'Real die',virtual:'Virtual die',correct:'Correct',typed:'Typed die',send:'Replace the result',cancel:'Cancel',corrected:'corrected',
    by:{player:'by the player',gm:'by the GM'},turn_passed:'The turn has passed: only the GM can correct this roll.',failed:'The correction could not be saved.',
    who:'A player'},
};
type Lang='fr'|'en';
const sign=(value:number)=>value<0?`− ${-value}`:`+ ${value}`;

/** « 14 (14, 7) + 5 = 19 » : le dé gardé, tous les dés lancés s'il y en a plus d'un, le bonus, le total. */
export function rollDetail(payload:any){
  const kept:number[]=payload.kept||[],dice:number[]=payload.dice||[],modifier=Number(payload.modifier)||0;
  return `${kept.join(' + ')}${dice.length>kept.length?` (${dice.join(', ')})`:''}${modifier?` ${sign(modifier)}`:''} = ${payload.total}`;
}

export function RollSource({source,lang}:{source?:string;lang:Lang}){
  const t=TEXT[lang],label=source==='manual'?t.real:t.virtual;
  return <span className={'roll-source '+(source==='manual'?'real':'virtual')} role="img" aria-label={label} title={label}>{source==='manual'?'🎲':'💻'}</span>;
}

function Correction({table,payload,onDone}:{table:Table;payload:any;onDone:()=>void}){
  const t=TEXT[table.lang],sides=Number((payload.terms||[]).find((x:any)=>x.sides)?.sides)||20;
  const [typed,setTyped]=useState<number[]>(()=>(payload.dice||[]).map(()=>0)),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  const wrong=typed.find(v=>v&&(v<1||v>sides)),ready=typed.every(v=>v>=1&&v<=sides);
  return <form className="fields roll-correction" onSubmit={async e=>{e.preventDefault();if(!ready||!table.me)return;setBusy(true);setError('');
      try{await api(`${table.base}/rolls/${String(payload.roll_id).split('/')[1]}/correction`,{method:'POST',body:JSON.stringify({operation_id:op(),entered:typed,lang:table.lang})},table.me.csrf_token);onDone();}
      catch(err){setError((err as Error).message==='turn_passed'?t.turn_passed:t.failed);}finally{setBusy(false);}}}>
    {typed.map((value,i)=><label key={i}>{typed.length>1?`${t.typed} ${i+1}`:t.typed}
      <input className="die-input" type="number" inputMode="numeric" pattern="[0-9]*" min={1} max={sides} required autoFocus={i===0} value={value||''}
        onChange={e=>setTyped(old=>old.map((v,j)=>j===i?Number(e.target.value):v))}/></label>)}
    {wrong!==undefined&&<p className="error" role="alert">{impossible(wrong,1,sides,table.lang)}</p>}
    {error&&<p className="error" role="alert">{error}</p>}
    <div className="controls"><button disabled={busy||!ready}>{t.send}</button><button type="button" className="quiet" onClick={onDone}>{t.cancel}</button></div>
  </form>;
}

export function RollLine({event,table,subject,host=false,lang}:{event:Event;table?:Table;subject:string;host?:boolean;lang:Lang}){
  const payload=event.payload,t=TEXT[lang],[editing,setEditing]=useState(false);
  const last=(payload.corrections||[]).at(-1);
  const mine=payload.actor_sub===subject,allowed=table&&payload.source==='manual'&&(host||mine);
  return <article className={'event roll-line'+(payload.undone?' undone':'')}>
    <small><RollSource source={payload.source} lang={lang}/> {payload.undone?(lang==='en'?'Undone · ':'Annulé · '):''}{mine?(lang==='en'?'You':'Vous'):t.who} · {payload.expression}{payload.reason?' · '+payload.reason:''}</small>
    <p><strong>{rollDetail(payload)}</strong>{last&&<small> · {t.corrected} {t.by[last.by as 'player'|'gm']}</small>}</p>
    {allowed&&!editing&&<button type="button" className="quiet" onClick={()=>setEditing(true)}>{t.correct}</button>}
    {allowed&&editing&&<Correction table={table!} payload={payload} onDone={()=>setEditing(false)}/>}
  </article>;
}

/** Latest public rolls on the TV: each new (or corrected) roll shows for a few seconds. `since` is the table's last sequence
 *  number when the TV arrived: the history replayed after it is not shown again. `moduleRead`: without the campaign's rules
 *  module nothing says what a natural 20 or 1 means, so no roll is called critical. */
export function TvRolls({events,lang,nameOf,since,moduleRead=false}:{events:Event[];lang:Lang;nameOf:(subject:string)=>string;since:number;moduleRead?:boolean}){
  const keyOf=(e:Event)=>`${e.payload.roll_id}:${(e.payload.corrections||[]).length}`;
  const start=useRef(since);
  const rolls=events.filter(e=>e.type==='roll.result'&&e.payload.visibility==='public'&&(e.seq||0)>start.current);
  const known=useRef<Set<string>>(new Set());
  const [shown,setShown]=useState<Event[]>([]);
  const latest=rolls.at(-1)&&keyOf(rolls.at(-1)!);
  useEffect(()=>{
    const fresh=rolls.filter(e=>!known.current.has(keyOf(e)));
    if(!fresh.length)return;
    fresh.forEach(e=>known.current.add(keyOf(e)));
    setShown(old=>[...old.filter(o=>!fresh.some(f=>f.payload.roll_id===o.payload.roll_id)),...fresh].slice(-3));
    const timer=setTimeout(()=>setShown(old=>old.filter(o=>!fresh.includes(o))),9000);
    return()=>clearTimeout(timer);
  },[latest]);
  if(!shown.length)return null;
  return <section className="tv-roll-feed" aria-live="polite" aria-label={lang==='en'?'Rolls':'Jets'}>
    {shown.map(e=>{const p=e.payload,crit=moduleRead?p.crit:null;
      return <div key={keyOf(e)} className={'tv-roll'+(crit?' '+crit:'')} role="status">
        <RollSource source={p.source} lang={lang}/>
        <span className="tv-roll-who">{nameOf(p.actor_sub)}{p.reason?' · '+String(p.reason).split(' · ')[0]:''}</span>
        <span className="tv-roll-detail">{(p.kept||[]).join(' + ')}{(p.dice||[]).length>(p.kept||[]).length&&<small> ({p.dice.join(', ')})</small>}{p.modifier?<> {sign(p.modifier)}</>:null}</span>
        <strong className="tv-roll-total" data-field="total">= {p.total}</strong>
      </div>;})}
  </section>;
}

/** YVE-542 : le MJ voit aussitôt les jets des joueurs (secrets compris, marqués 🔒), avec le même détail que le téléphone et
 *  la télé : en haut de son écran les derniers jets, et le jet qui vient d'arriver quelques secondes en bas de l'écran,
 *  où qu'il soit dans la page. `since` : le dernier rang du plateau à l'arrivée, l'historique rejoué ne surgit pas. */
export function GmRolls({events,lang,nameOf,subject,since}:{events:Event[];lang:Lang;nameOf:(subject:string)=>string;subject:string;since:number}){
  const rolls=events.filter(e=>e.type==='roll.result'&&Array.isArray(e.payload.kept)&&e.payload.actor_sub!==subject);
  const start=useRef(since),[fresh,setFresh]=useState<Event|null>(null);
  const latest=rolls.at(-1),key=latest&&`${latest.payload.roll_id}:${(latest.payload.corrections||[]).length}`;
  useEffect(()=>{
    if(!latest||(latest.seq||0)<=start.current)return;
    setFresh(latest);
    const timer=setTimeout(()=>setFresh(null),8000);
    return()=>clearTimeout(timer);
  },[key]);// eslint-disable-line react-hooks/exhaustive-deps
  if(!rolls.length)return null;
  const line=(e:Event)=>{const p=e.payload,who=nameOf(p.actor_sub),reason=String(p.reason||'');
    return <><span><RollSource source={p.source} lang={lang}/> {p.visibility==='gm'?'🔒 ':''}{reason.includes(who)?reason:[who,reason].filter(Boolean).join(' · ')}</span>
      <strong data-field="detail">{rollDetail(p)}</strong></>;};
  return <>
    <section className="panel gm-rolls" aria-label={lang==='en'?'Latest rolls':'Derniers jets'}>
      <h2>{lang==='en'?'Latest rolls':'Derniers jets'}</h2>
      <ul className="list">{rolls.slice(-4).reverse().map(e=><li key={e.payload.roll_id} className={'gm-roll'+(e.payload.visibility==='gm'?' secret':'')}>{line(e)}</li>)}</ul>
    </section>
    {fresh&&<p className={'gm-roll-toast'+(fresh.payload.visibility==='gm'?' secret':'')} role="status">🎲 {line(fresh)}</p>}
  </>;
}
