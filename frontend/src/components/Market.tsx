/** Étal du marchand (CDC Butin, lot 4, BU-15 à BU-19), en un écran, pendant la narration.
 *
 * Joueur : les marchandises et leur prix, « Acheter » en un clic (sa bourse, ou la caisse commune), marchander une fois
 * par objet (Persuasion, Tromperie, Intimidation : la difficulté reste cachée), vendre ce que tient son personnage ou le
 * sac commun au prix de rachat du marchand.
 * MJ : ouvrir l'étal d'un marchand préparé, fixer un autre prix, refuser, montrer le stock caché, fermer l'étal.
 */
import {useState} from 'react';
import {api} from '../api';
import {op} from '../modes';
import type {Market,MarketLine,MarketStall} from '../hooks/useMarket';
import type {Table} from '../hooks/useTable';
import {useRulesModule,type RulesModule} from '../hooks/useRulesModule';

const TEXT={
  fr:{title:'Marchand',buy:'Acheter',party:'avec la caisse',sell:'Vendre',haggle:'Marchander',sold:'Épuisé',refused:'Refusé',noPrice:'Prix à demander',
    won:'Marchandage réussi',lost:'Marchandage raté',
    yours:'À vendre',noBuy:'Ce marchand ne rachète rien.',nothing:'Rien à vendre.',open:'Ouvrir un étal',none:'Aucun marchand préparé dans le scénario.',
    close:'Fermer l’étal',price:'Prix (pc)',set:'Fixer',refuse:'Refuser',accept:'Accepter',show:'Montrer',hide:'Cacher',hidden:'caché',dc:'DD du marchandage',
    log:'Derniers échanges',bought:'achète',soldBy:'vend',bag:'sac commun',you:'vous'},
  en:{title:'Merchant',buy:'Buy',party:'with the party purse',sell:'Sell',haggle:'Haggle',sold:'Sold out',refused:'Refused',noPrice:'Ask the price',
    won:'Haggling worked',lost:'Haggling failed',
    yours:'For sale',noBuy:'This merchant buys nothing.',nothing:'Nothing to sell.',open:'Open a stall',none:'No merchant prepared in the scenario.',
    close:'Close the stall',price:'Price (cp)',set:'Set',refuse:'Refuse',accept:'Accept',show:'Show',hide:'Hide',hidden:'hidden',dc:'Haggle DC',
    log:'Latest trades',bought:'buys',soldBy:'sells',bag:'party bag',you:'you'},
};
/** Prix dans les pièces de rendu de la monnaie du module de règles (`change`, ex. po, pa, pc en 5e) ; affichage seulement :
 *  les prix viennent du moteur de règles, en plus petite pièce. */
export const coins=(cp:number|null,module:RulesModule)=>{
  if(cp===null)return '—';
  const change=module.change.map(id=>module.coins.find(c=>c.id===id)).filter((c):c is RulesModule['coins'][number]=>Boolean(c));
  if(!change.length)return String(cp);
  let left=cp;
  const parts=change.map(c=>{const n=Math.floor(left/c.value);left-=n*c.value;return [n,c.abbreviation] as const;});
  return parts.filter(([n])=>n>0).map(([n,c])=>`${n} ${c}`).join(' ')||`0 ${change.at(-1)!.abbreviation}`;
};

type Props={table:Table;market:Market;nameOf:(ref:string)=>string;gm?:boolean};

export function MarketPanel({table,market,nameOf,gm=false}:Props){
  const t=TEXT[table.lang];
  if(!market.open.length&&!gm)return null;
  return <section className="panel market" aria-label={t.title}>
    <h2>⚖️ {t.title}</h2>
    {gm&&<OpenStall table={table} market={market}/>}
    {market.open.map(stall=><Stall key={stall.stall_id} table={table} stall={stall} nameOf={nameOf} gm={gm}/>)}
  </section>;
}

function Stall({table,stall,nameOf,gm}:{table:Table;stall:MarketStall;nameOf:(ref:string)=>string;gm:boolean}){
  const t=TEXT[table.lang],mine=table.context?.character_ref||'',module=useRulesModule(table);
  // Un échange envoyé bloque son bouton jusqu'à la prochaine mise à jour de l'étal : pas de double achat.
  const [sent,setSent]=useState<{at:string;keys:string[]}>({at:'',keys:[]});
  const waiting=(key:string)=>sent.at===stall.updated_at&&sent.keys.includes(key);
  const send=(type:string,payload:Record<string,unknown>)=>{
    if(type==='market.trade'){const key=String(payload.line_id||payload.item_id);setSent(old=>({at:stall.updated_at,keys:old.at===stall.updated_at?[...old.keys,key]:[key]}));}
    table.game.send(type,{stall_id:stall.stall_id,...payload});};
  const haggled=(side:string,target:string)=>stall.haggles.find(h=>h.side===side&&h.target===target&&h.character_ref===mine);
  const price=(side:'buy'|'sell',target:string,base:number|null)=>{const h=haggled(side,target);return h?.success?h.new_price_cp:base;};
  const sellable=Object.entries(stall.quotes).filter(([,q])=>gm||q.holder==='party'||q.holder===mine);
  return <article className="market-stall">
    <h3>{stall.merchant}{gm&&typeof stall.haggle_dc==='number'&&<small className="muted"> · {t.dc} {stall.haggle_dc}</small>}</h3>
    <ul className="list market-lines">{stall.stock.map(line=><li key={line.line_id} className={line.hidden?'muted':''}>
      <div className="market-item"><strong>{line.name}{line.quantity>1?` ×${line.quantity}`:''}{line.hidden?` · ${t.hidden}`:''}</strong>
        {line.description&&<small>{line.description}</small>}
        <small>{line.refused?t.refused:line.price_cp===null?t.noPrice:coins(price('buy',line.line_id,line.price_cp),module)}</small>
        <HaggleNote table={table} h={haggled('buy',line.line_id)}/></div>
      {!gm&&mine&&<Buy table={table} line={line} send={send} haggled={Boolean(haggled('buy',line.line_id))} waiting={waiting(line.line_id)}/>}
      {gm&&<Answer table={table} send={send} target={{line_id:line.line_id}} line={line}/>}
    </li>)}</ul>
    <h4>{t.yours}</h4>
    {!stall.buys?<p className="muted">{t.noBuy}</p>:sellable.length?<ul className="list market-lines">{sellable.map(([item,q])=><li key={item}>
      <div className="market-item"><strong>{q.name}{q.quantity>1?` ×${q.quantity}`:''}</strong>
        <small>{q.holder==='party'?t.bag:q.holder===mine?t.you:nameOf(q.holder)} · {q.refused?t.refused:q.price_cp===null?t.noPrice:coins(price('sell',item,q.price_cp),module)}</small>
        <HaggleNote table={table} h={haggled('sell',item)}/></div>
      {!gm&&mine&&<div className="market-actions">
        <button disabled={q.refused||q.price_cp===null||waiting(item)} onClick={()=>send('market.trade',{operation_id:op(),side:'sell',item_id:item,quantity:1,payer:q.holder==='party'?'party':'character'})}>{t.sell}</button>
        {!haggled('sell',item)&&q.price_cp!==null&&!q.refused&&<Haggle table={table} onPick={skill=>send('market.haggle',{side:'sell',item_id:item,skill})}/>}</div>}
      {gm&&<div className="market-actions"><Answer table={table} send={send} target={{item_id:item}}/>
        <button className="secondary small" disabled={q.refused||q.price_cp===null||waiting(item)} onClick={()=>send('market.trade',{operation_id:op(),side:'sell',item_id:item,quantity:1,
          ...(q.holder==='party'?{payer:'party'}:{payer:'character',character_ref:q.holder})})}>{t.sell}</button></div>}
    </li>)}</ul>:<p className="muted">{t.nothing}</p>}
    {stall.trades.length>0&&<details className="market-log"><summary>{t.log}</summary><ul className="list">{stall.trades.slice(-5).reverse().map(row=><li key={row.operation_id}>
      <small>{row.character_ref?(row.character_ref===mine?t.you:nameOf(row.character_ref)):t.bag} {row.side==='buy'?t.bought:t.soldBy} {row.name}{row.quantity>1?` ×${row.quantity}`:''} · {coins(row.price_cp,module)}</small></li>)}</ul></details>}
    {gm&&<div className="controls"><button className="secondary" onClick={()=>send('market.close',{})}>{t.close}</button></div>}
  </article>;
}

function HaggleNote({table,h}:{table:Table;h?:{success:boolean;total:number|null}}){
  const t=TEXT[table.lang];
  return h?<small className={h.success?'good':'danger'}>🎲 {h.total??''} · {h.success?t.won:t.lost}</small>:null;
}

function Buy({table,line,send,haggled,waiting}:{table:Table;line:MarketLine;send:(type:string,payload:Record<string,unknown>)=>void;haggled:boolean;waiting:boolean}){
  const t=TEXT[table.lang],blocked=line.refused||line.price_cp===null||line.quantity<1||waiting;
  return <div className="market-actions">
    <button disabled={blocked} onClick={()=>send('market.trade',{operation_id:op(),side:'buy',line_id:line.line_id,quantity:1,payer:'character'})}>{line.quantity<1?t.sold:t.buy}</button>
    <button className="secondary small" disabled={blocked} onClick={()=>send('market.trade',{operation_id:op(),side:'buy',line_id:line.line_id,quantity:1,payer:'party'})}>{t.party}</button>
    {!haggled&&!blocked&&<Haggle table={table} onPick={skill=>send('market.haggle',{side:'buy',line_id:line.line_id,skill})}/>}
  </div>;
}

function Haggle({table,onPick}:{table:Table;onPick:(skill:string)=>void}){
  const t=TEXT[table.lang],skills=useRulesModule(table).skills;
  return <details className="market-haggle"><summary>{t.haggle}</summary>
    {['persuasion','deception','intimidation'].map(skill=><button key={skill} className="secondary small" onClick={()=>onPick(skill)}>{skills.find(k=>k.id===skill)?.label||skill}</button>)}</details>;
}

/** BU-19 : le MJ joue le marchand. */
function Answer({table,send,target,line}:{table:Table;send:(type:string,payload:Record<string,unknown>)=>void;target:Record<string,string>;line?:MarketLine}){
  const t=TEXT[table.lang];
  const [cp,setCp]=useState('');
  return <form className="market-answer" onSubmit={e=>{e.preventDefault();if(cp!=='')send('market.set',{...target,price_cp:Number(cp)});}}>
    <label>{t.price}<input type="number" min={0} inputMode="numeric" value={cp} onChange={e=>setCp(e.target.value)}/></label>
    <button className="secondary small">{t.set}</button>
    <button type="button" className="secondary small" onClick={()=>send('market.set',{...target,refused:!line?.refused})}>{line?.refused?t.accept:t.refuse}</button>
    {line?.hidden!==undefined&&<button type="button" className="secondary small" onClick={()=>send('market.set',{...target,hidden:!line.hidden})}>{line.hidden?t.show:t.hide}</button>}
  </form>;
}

function OpenStall({table,market}:{table:Table;market:Market}){
  const t=TEXT[table.lang];
  const [list,setList]=useState<{element_id:string;name:string}[]|null>(null);
  const load=()=>api(table.base+'/market-stalls/candidates').then(value=>setList(value.items)).catch(err=>table.setError(err.message));
  return <details className="market-open" onToggle={e=>{if((e.target as HTMLDetailsElement).open)load();}}>
    <summary>{t.open}</summary>
    {list&&(list.length?<ul className="list">{list.map(row=><li key={row.element_id}><span>{row.name}</span>
      <button disabled={table.busy} onClick={async()=>{const stall=await table.mutate('/market-stalls',{element_id:row.element_id,lang:table.lang});if(stall)market.merge([stall]);}}>{t.open}</button></li>)}</ul>
    :<p className="muted">{t.none}</p>)}
  </details>;
}
