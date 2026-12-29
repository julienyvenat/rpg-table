/** Écran du butin (CDC Butin, lot 1, BU-4 à BU-7).
 *
 * Joueur : le butin ouvert par le MJ, « Je le veux » sur chaque objet, caisse commune ou parts égales, « J'ai fini ».
 * Quand tous les joueurs présents ont fini (ou que le MJ partage), le serveur tire un d20 par réclamant d'un objet
 * disputé ; le plus haut l'emporte. Un objet inconnu n'est montré que par son nom et sa description.
 * MJ : ouvrir un butin de la campagne, attribuer ou retirer un objet à la main, partager quand il veut.
 */
import {useState} from 'react';
import {api} from '../api';
import {op} from '../modes';
import type {Loot,LootShare} from '../hooks/useLoot';
import type {Table} from '../hooks/useTable';
import {useRulesModule,type RulesModule} from '../hooks/useRulesModule';

const TEXT={
  fr:{title:'Butin',want:'Je le veux',unwant:'Je n’en veux plus',unknown:'Objet inconnu',contested:'Dé en cas de conflit',purse:'Caisse commune',
    split:'Parts égales',coins:'Argent',done:'J’ai fini',undo:'Je reprends',ready:(n:number,of:number)=>`${n}/${of} ont fini`,sharing:'Partage en cours…',
    retry:'Reprendre le partage',shared:'Butin partagé',bag:'sac commun',taken:'déjà pris ailleurs',heavy:'charge dépassée',you:'vous',
    share:'Partager maintenant',open:'Ouvrir un butin',load:'Butins de la campagne',none:'Aucun butin à ouvrir.',assign:'Attribuer',to:'À',
    prepared:'préparé',found:'trouvé',each:(n:number,c:string)=>`${n} ${c} chacun`,rest:'Le reste va au sac commun.'},
  en:{title:'Loot',want:'I want it',unwant:'I don’t want it',unknown:'Unknown item',contested:'Die roll if contested',purse:'Party purse',
    split:'Equal shares',coins:'Money',done:'I’m done',undo:'Not yet',ready:(n:number,of:number)=>`${n}/${of} done`,sharing:'Sharing…',
    retry:'Resume sharing',shared:'Loot shared',bag:'party bag',taken:'already taken elsewhere',heavy:'over capacity',you:'you',
    share:'Share now',open:'Open a loot',load:'Campaign loot',none:'No loot to open.',assign:'Assign',to:'To',
    prepared:'prepared',found:'found',each:(n:number,c:string)=>`${n} ${c} each`,rest:'The rest goes to the party bag.'},
};
// Coin abbreviations of the campaign's rules module (SR-12), e.g. « po » for gp in 5e.
const abbreviation=(module:RulesModule,coin:string)=>module.coins.find(c=>c.id===coin)?.abbreviation||coin;
const money=(coins:Record<string,number>,module:RulesModule)=>Object.entries(coins).filter(([,n])=>n>0).map(([c,n])=>`${n} ${abbreviation(module,c)}`).join(', ');

type Props={table:Table;loot:Loot;nameOf:(ref:string)=>string};

export function LootPanel({table,loot,nameOf,gm=false}:Props&{gm?:boolean}){
  const t=TEXT[table.lang];
  if(!loot.open.length&&!loot.last&&!gm)return null;
  return <section className="panel loot" aria-label={t.title}>
    <h2>💰 {t.title}</h2>
    {gm&&<OpenLoot table={table} loot={loot}/>}
    {loot.open.map(share=><OpenShare key={share.share_id} table={table} share={share} nameOf={nameOf} gm={gm}/>)}
    {loot.last&&<Result table={table} share={loot.last} nameOf={nameOf} gm={gm}/>}
  </section>;
}

function OpenShare({table,share,nameOf,gm}:{table:Table;share:LootShare;nameOf:(ref:string)=>string;gm:boolean}){
  const t=TEXT[table.lang],mine=table.context?.character_ref||'',module=useRulesModule(table);
  const send=(type:string,payload:Record<string,unknown>)=>table.game.send(type,{share_id:share.share_id,...payload});
  const open=share.status==='open',players=(table.context?.participants||[]).filter(p=>p.role==='player'&&p.character_ref).length;
  const ready=share.ready.includes(mine);
  return <article className="loot-share">
    <h3>{share.title}</h3>
    <ul className="list loot-items">{share.items.map(item=>{
      const claims=share.claims[item.item_id]||[],wanted=claims.includes(mine);
      return <li key={item.item_id} className={wanted?'chosen':''}>
        <div className="loot-item"><strong>{item.name}{item.quantity>1?` ×${item.quantity}`:''}</strong>
          {!item.identified&&<span className="da-chip">{t.unknown}</span>}
          {item.description&&<small>{item.description}</small>}
          {item.assigned_to?<small>→ {nameOf(item.assigned_to)}</small>:claims.length>0&&<small>{claims.map(ref=>ref===mine?t.you:nameOf(ref)).join(', ')}{claims.length>1?` · 🎲 ${t.contested}`:''}</small>}
        </div>
        {!gm&&mine&&open&&!item.assigned_to&&<button className={wanted?'secondary':''} aria-pressed={wanted}
          onClick={()=>send('loot.claim',{item_id:item.item_id,claimed:!wanted})}>{wanted?t.unwant:t.want}</button>}
        {gm&&open&&<Assign table={table} share={share} item={item.item_id} nameOf={nameOf}/>}
      </li>;})}</ul>
    {Object.keys(share.coins).length>0&&<fieldset className="loot-coins"><legend>{t.coins} · {money(share.coins,module)}</legend>
      {(['purse','split'] as const).map(mode=><label key={mode}><input type="radio" name={'coins-'+share.share_id} checked={share.coin_mode===mode} disabled={!open}
        onChange={()=>send('loot.coins',{mode})}/>{mode==='purse'?t.purse:t.split}</label>)}</fieldset>}
    {open?<div className="controls">
      {!gm&&mine&&<button className={ready?'secondary':''} aria-pressed={ready} onClick={()=>send('loot.ready',{ready:!ready})}>{ready?t.undo:t.done}</button>}
      {gm&&<button onClick={()=>send('loot.resolve',{})}>{t.share}</button>}
      <small className="muted" role="status">{t.ready(share.ready.length,players)} · {t.rest}</small></div>
    :<div className="controls"><p role="status">⏳ {t.sharing}</p><button className="secondary" onClick={()=>send('loot.resolve',{})}>{t.retry}</button></div>}
  </article>;
}

function Result({table,share,nameOf,gm}:{table:Table;share:LootShare;nameOf:(ref:string)=>string;gm:boolean}){
  const t=TEXT[table.lang],mine=table.context?.character_ref||'',module=useRulesModule(table);
  const who=(ref:string)=>ref==='party'?t.bag:ref===mine?t.you:nameOf(ref);
  return <article className="loot-share loot-result" aria-live="polite">
    <h3>{t.shared} · {share.title}</h3>
    <ul className="list">{share.items.map(item=>{
      const entry=share.outcome?.[item.item_id],to=item.assigned_to||entry?.to||'party';
      return <li key={item.item_id}><div className="loot-item"><strong>{item.name} → {entry?.status==='skipped'?t.taken:who(to)}</strong>
        {entry?.rounds.map((round,i)=><small key={i}>🎲 {round.map(roll=>`${who(roll.character_ref)} ${roll.total}`).join(' · ')}</small>)}
        {entry?.encumbrance&&entry.encumbrance!=='within'&&<small className="danger">⚠ {t.heavy}</small>}</div>
        {gm&&<Assign table={table} item={item.item_id} nameOf={nameOf}/>}</li>;})}</ul>
    {share.coin_mode==='split'&&share.split&&Object.keys(share.split).length>0
      ?<p>{Object.entries(share.split).map(([c,part])=>t.each(part.each,abbreviation(module,c))).join(', ')}</p>
      :Object.keys(share.coins).length>0&&<p>{money(share.coins,module)} → {t.purse}</p>}
  </article>;
}

/** BU-7 : le MJ attribue un objet à un personnage ou le remet au sac commun, pendant le partage ou après. */
function Assign({table,share,item,nameOf}:{table:Table;share?:LootShare;item:string;nameOf:(ref:string)=>string}){
  const t=TEXT[table.lang];
  const refs=(table.context?.participants||[]).map(p=>p.character_ref).filter((ref):ref is string=>Boolean(ref));
  const [to,setTo]=useState('party');
  return <form className="loot-assign" onSubmit={e=>{e.preventDefault();table.game.send('loot.assign',{operation_id:op(),item_id:item,to,...(share?{share_id:share.share_id}:{})});}}>
    <label>{t.to}<select value={to} onChange={e=>setTo(e.target.value)}><option value="party">{t.bag}</option>{refs.map(ref=><option key={ref} value={ref}>{nameOf(ref)}</option>)}</select></label>
    <button className="secondary small">{t.assign}</button></form>;
}

function OpenLoot({table,loot}:{table:Table;loot:Loot}){
  const t=TEXT[table.lang],module=useRulesModule(table);
  const [list,setList]=useState<{loot_id:string;title:string;status:string;items:number;coins:Record<string,number>}[]|null>(null);
  const load=()=>api(table.base+'/loot-shares/candidates').then(value=>setList(value.items)).catch(err=>table.setError(err.message));
  const opened=new Set(loot.open.map(share=>share.loot_id));
  return <details className="loot-open" onToggle={e=>{if((e.target as HTMLDetailsElement).open)load();}}>
    <summary>{t.open}</summary>
    {list&&(list.filter(row=>!opened.has(row.loot_id)).length?<ul className="list">{list.filter(row=>!opened.has(row.loot_id)).map(row=><li key={row.loot_id}>
      <span>{row.title} <small className="muted">· {row.status==='prepared'?t.prepared:t.found} · {row.items}{Object.keys(row.coins).length?' · '+money(row.coins,module):''}</small></span>
      <button disabled={table.busy} onClick={async()=>{const share=await table.mutate('/loot-shares',{loot_id:row.loot_id,lang:table.lang});if(share){loot.merge([share]);load();}}}>{t.open}</button></li>)}</ul>
    :<p className="muted">{t.none}</p>)}
  </details>;
}
