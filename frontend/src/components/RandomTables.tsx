/** Tables aléatoires (CDC Tables aléatoires, lot 3, TA-5, TA-10, TA-11, TA-12).
 *
 * MJ : une table d'un clic (tables de base des règles et tables de l'univers), résultat privé ; relancer, choisir soi-même
 * une ligne, l'utiliser, ou la montrer sur la télé. Rien de ce panneau n'est demandé ni affiché côté joueur ou TV.
 * TV : un tirage montré par le MJ s'affiche avec un dé qui roule, puis la ligne tirée.
 */
import {useCallback,useEffect,useMemo,useRef,useState} from 'react';
import {api} from '../api';
import {prefersReducedMotion} from '../fx';
import type {Table} from '../hooks/useTable';
import type {Event} from '../types';

type Die={faces:number;value:number}|null;
type TableItem={id:string;name:string;category:string;origin:string;status:string|null;rows:number};
type Draw={id:string;table:string;name:string;category:string;mode:'roll'|'reroll'|'choice';reroll_of:string|null;
  result:{row?:string;label:string;ref?:string;count?:number;xp?:number};steps:{name:string;die:Die;row:string;eligible:number;filtered:number}[];
  context:{party?:{level:number;size:number}|null;budget_xp?:number|null}|null;proposed:boolean;used:boolean;shown:boolean;created_at:string};
type Listing={tables:TableItem[];party:{level:number;size:number}|null;unavailable:string[];draws:Draw[]};
type Referral={reason:string;table:string};
type Shown={draw_id:string;name:string;category:string;label:string;count:number|null;die:Die;lang:'en'|'fr'};

const WORDS={
  fr:{title:'Tables aléatoires',private:'Privé MJ',filter:'Chercher une table',party:(l:number,n:number)=>`Groupe niveau ${l} · ${n} personnage${n>1?'s':''}`,noParty:'Niveau du groupe inconnu',
    base:'Règles',universe:'Univers',none:'Aucune table.',unavailable:{rules:'Tables des règles indisponibles.',codex:'Tables de l’univers indisponibles.'} as Record<string,string>,
    reroll:'Relancer',choose:'Choisir une ligne',take:'Prendre cette ligne',cancel:'Annuler',use:'Utiliser',used:'Utilisé',show:'Montrer sur la télé',shown:'Montré sur la télé',
    die:(d:Die)=>d?`d${d.faces} → ${d.value}`:'ligne choisie',proposed:'Table proposée, à relire',recent:'Tirages précédents',
    mode:{roll:'tirage',reroll:'relance',choice:'choix du MJ'} as Record<string,string>,
    referral:{table_empty:'Cette table est vide : rien n’est tiré.',table_filtered:'Aucune ligne de cette table ne convient au niveau du groupe ou aux limites des joueurs : rien n’est tiré.',limits_unavailable:'Les limites des joueurs sont illisibles : rien n’est tiré.',
      insufficient_context:'Cette table dépend du niveau du groupe, inconnu ici : rien n’est tiré.',rules_absent:'Pas de règles dans cet univers : rien n’est tiré.',
      rules_unavailable:'Le moteur de règles ne répond pas : rien n’est tiré.',invalid_request:'Le moteur de règles refuse cette table : rien n’est tiré.',
      dice_not_supported:'Dé non pris en charge : rien n’est tiré.'} as Record<string,string>,
    category:{encounter:'Rencontre',loot:'Butin',name:'Nom',rumor:'Rumeur',event:'Événement',other:'Autre',trinket:'Babiole',magic_item:'Objet magique',treasure:'Trésor'} as Record<string,string>},
  en:{title:'Random tables',private:'GM only',filter:'Find a table',party:(l:number,n:number)=>`Party level ${l} · ${n} character${n>1?'s':''}`,noParty:'Party level unknown',
    base:'Rules',universe:'Universe',none:'No table.',unavailable:{rules:'Rules tables unavailable.',codex:'Universe tables unavailable.'} as Record<string,string>,
    reroll:'Roll again',choose:'Choose a row',take:'Take this row',cancel:'Cancel',use:'Use',used:'Used',show:'Show on the TV',shown:'Shown on the TV',
    die:(d:Die)=>d?`d${d.faces} → ${d.value}`:'row chosen',proposed:'Proposed table, to review',recent:'Previous draws',
    mode:{roll:'draw',reroll:'reroll',choice:'GM choice'} as Record<string,string>,
    referral:{table_empty:'This table is empty: nothing is drawn.',table_filtered:'No row of this table suits the party level or the players’ limits: nothing is drawn.',limits_unavailable:'The players’ limits cannot be read: nothing is drawn.',
      insufficient_context:'This table depends on the party level, unknown here: nothing is drawn.',rules_absent:'No rules in this universe: nothing is drawn.',
      rules_unavailable:'The rules engine does not answer: nothing is drawn.',invalid_request:'The rules engine refuses this table: nothing is drawn.',
      dice_not_supported:'Unsupported die: nothing is drawn.'} as Record<string,string>,
    category:{encounter:'Encounter',loot:'Loot',name:'Name',rumor:'Rumour',event:'Event',other:'Other',trinket:'Trinket',magic_item:'Magic item',treasure:'Treasure'} as Record<string,string>}};

const resultText=(draw:Draw)=>(draw.result.count&&draw.result.count>1&&!/^\d/.test(draw.result.label)?`${draw.result.count} × `:'')+draw.result.label;

export function RandomTablesPanel({table}:{table:Table}){
  const words=WORDS[table.lang];
  const [listing,setListing]=useState<Listing|null>(null),[filter,setFilter]=useState(''),[current,setCurrent]=useState<Draw|null>(null);
  const [referral,setReferral]=useState<Referral|null>(null),[rows,setRows]=useState<{id:string;label:string}[]|null>(null),[row,setRow]=useState('');
  const load=useCallback(()=>api(`${table.base}/random-tables?lang=${table.lang}`).then((value:Listing)=>{if(Array.isArray(value?.tables))setListing(value);}).catch(()=>{}),[table.base,table.lang]);
  useEffect(()=>{if(table.ready)load();},[table.ready,load]);
  const last=table.game.events.at(-1);
  // Un autre écran du MJ a tiré, utilisé ou montré : `random_table.drawn` ne vient qu'au MJ.
  useEffect(()=>{if(last?.type==='random_table.drawn'){const draw=last.payload as Draw;setCurrent(old=>old&&old.id===draw.id?draw:old);load();}},[last,load]);
  const run=async(body:Record<string,unknown>)=>{
    const done=await table.mutate('/random-tables/draws',{lang:table.lang,...body}) as {draw:Draw|null;referral:Referral|null}|null;
    if(!done)return;
    setRows(null);setReferral(done.referral);if(done.draw)setCurrent(done.draw);load();
  };
  const mark=async(action:'use'|'show',draw:Draw)=>{const done=await table.mutate(`/random-tables/${action}`,{draw_id:draw.id}) as {draw:Draw}|null;if(done){setCurrent(done.draw);load();}};
  const choose=async(draw:Draw)=>{
    const found=await api(`${table.base}/random-tables/rows?table=${encodeURIComponent(draw.table)}&lang=${table.lang}`).catch(()=>null);
    if(found?.rows){setRows(found.rows);setRow(found.rows[0]?.id||'');}
  };
  const shownTables=useMemo(()=>{const needle=filter.trim().toLowerCase();
    return (listing?.tables||[]).filter(t=>!needle||t.name.toLowerCase().includes(needle)||(words.category[t.category]||t.category).toLowerCase().includes(needle));},[listing,filter,words]);
  const groups:[string,TableItem[]][]=[[words.universe,shownTables.filter(t=>t.id.startsWith('codex:'))],[words.base,shownTables.filter(t=>t.id.startsWith('rules:'))]];
  return <section className="panel random-tables" aria-label={words.title}>
    <div className="section-title"><h2>🎲 {words.title}</h2><span>{words.private}</span></div>
    <p className="muted small">{listing?.party?words.party(listing.party.level,listing.party.size):words.noParty}</p>
    {listing?.unavailable.map(source=><p key={source} className="muted small" role="status">{words.unavailable[source]}</p>)}
    {referral&&<p className="random-referral" role="alert">{words.referral[referral.reason]||words.referral.rules_unavailable}</p>}
    {current&&<article className="random-draw" data-draw={current.id} aria-live="polite">
      <small>{current.name} · {words.mode[current.mode]} · {words.die(current.steps[0]?.die||null)}</small>
      <strong className="random-result">{resultText(current)}</strong>
      {current.steps.length>1&&<small>{current.steps.slice(1).map(s=>`${s.name} : ${s.row}`).join(' · ')}</small>}
      {current.proposed&&<span className="da-chip">{words.proposed}</span>}
      <div className="random-actions">
        <button className="secondary small" disabled={table.busy} onClick={()=>run({reroll_of:current.id})}>{words.reroll}</button>
        <button className="secondary small" disabled={table.busy} onClick={()=>choose(current)}>{words.choose}</button>
        <button className="secondary small" disabled={table.busy||current.used} aria-pressed={current.used} onClick={()=>mark('use',current)}>{current.used?words.used:words.use}</button>
        <button className="small" disabled={table.busy||current.shown} aria-pressed={current.shown} onClick={()=>mark('show',current)}>{current.shown?words.shown:words.show}</button>
      </div>
      {rows&&<form className="random-choose" onSubmit={e=>{e.preventDefault();run({table:current.table,choose:row});}}>
        <label>{words.choose}<select value={row} onChange={e=>setRow(e.target.value)}>{rows.map(r=><option key={r.id} value={r.id}>{r.label}</option>)}</select></label>
        <button disabled={table.busy||!row}>{words.take}</button> <button type="button" className="secondary" onClick={()=>setRows(null)}>{words.cancel}</button></form>}
    </article>}
    <label className="random-filter">{words.filter}<input type="search" value={filter} onChange={e=>setFilter(e.target.value)}/></label>
    {listing&&!shownTables.length&&<p className="muted small">{words.none}</p>}
    {groups.filter(([,items])=>items.length).map(([title,items])=><div key={title} className="random-group"><h3>{title}</h3>
      <div className="random-buttons">{items.map(t=><button key={t.id} className="secondary small" disabled={table.busy} data-table={t.id}
        title={words.category[t.category]||t.category} onClick={()=>run({table:t.id})}>{t.name}</button>)}</div></div>)}
    {Boolean(listing?.draws.length)&&<details><summary>{words.recent} ({listing!.draws.length})</summary>
      <ul className="list random-history">{listing!.draws.map(d=><li key={d.id}><button className="quiet" onClick={()=>setCurrent(d)}>
        <small>{d.name} · {words.mode[d.mode]}{d.used?' · '+words.used:''}{d.shown?' · '+words.shown:''}</small><br/>{resultText(d)}</button></li>)}</ul></details>}
  </section>;
}

/** TV (TA-12) : le dernier tirage montré, avec un dé qui roule puis la ligne tirée ; il s'efface seul. */
export function TvRandomDraw({events}:{events:Event[]}){
  const [shown,setShown]=useState<Shown|null>(null),[rolling,setRolling]=useState(false),[face,setFace]=useState(1);
  const seen=useRef(new WeakSet<object>());
  useEffect(()=>{for(const event of events){if(seen.current.has(event))continue;seen.current.add(event);
    if(event.type==='random_table.shown'){setShown(event.payload as Shown);setRolling(!prefersReducedMotion());}}},[events]);
  useEffect(()=>{if(!shown)return;
    const faces=shown.die?.faces||20;
    const spin=rolling?setInterval(()=>setFace(1+Math.floor(Math.random()*faces)),70):undefined;
    const stop=setTimeout(()=>{if(spin)clearInterval(spin);setRolling(false);},rolling?1200:0);
    const hide=setTimeout(()=>setShown(null),12000);
    return()=>{if(spin)clearInterval(spin);clearTimeout(stop);clearTimeout(hide);};
  },[shown?.draw_id]);
  if(!shown)return null;
  return <div className={'tv-random-draw '+(rolling?'rolling':'revealed')} role="status" aria-live="polite" data-draw={shown.draw_id}>
    <div className="die" aria-hidden="true"><span>{rolling?face:shown.die?shown.die.value:'★'}</span></div>
    <div className="dice-text"><small>{shown.name}</small>{rolling?<strong>…</strong>:<strong>{(shown.count&&shown.count>1&&!/^\d/.test(shown.label)?`${shown.count} × `:'')+shown.label}</strong>}</div>
  </div>;
}
