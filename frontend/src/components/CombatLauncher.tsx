/** YVE-543 : le MJ choisit qui combat ; un pion sans statistiques est signalé avant et n'empêche pas les autres de combattre.
 *  Placé en haut de l'écran du MJ en mode combat, avec chaque refus en français sous le bouton utilisé. */
import {useEffect,useState} from 'react';
import {api} from '../api';
import {MODES,label,op} from '../modes';
import type {Table} from '../hooks/useTable';
import type {Refusal} from '../hooks/useGameWebSocket';
import type {Mode,Token} from '../types';

type Readiness={token_id:string;ready:boolean;reason:string|null};

const names=(list:string[])=>list.length<2?list.join(''):list.slice(0,-1).join(', ')+' et '+list.at(-1);

/** Le refus de la table, en français, avec le nom des pions en cause. */
export function refusalText(refusal:Refusal,tokens:Token[]){
  const named=refusal.details.map(d=>tokens.find(t=>t.id===d?.token_id)).filter(Boolean).map(t=>'« '+label(t!.name)+' »');
  const removed=refusal.type==='token.delete'?tokens.find(t=>t.id==='token/'+refusal.payload.token_id):undefined;
  switch(refusal.code){
    case 'insufficient_data':return named.length
      ?`Initiative non lancée : ${names(named)} ${named.length>1?'n’ont':'n’a'} pas de statistiques de combat (fiche ou bloc de statistiques). Décochez ${named.length>1?'ces pions':'ce pion'} ou complétez ${named.length>1?'leurs':'sa'} fiche.`
      :'Initiative non lancée : un pion n’a pas de statistiques de combat.';
    case 'not_found':return refusal.type==='token.delete'?'Ce pion n’est déjà plus sur la carte.':'Un pion choisi n’est plus sur la carte : vérifiez la liste et relancez.';
    case 'conflict':return refusal.type==='combat.start'?'La partie a changé entre-temps (un combat est peut-être déjà lancé) : vérifiez puis relancez.'
      :`La partie a changé entre-temps${removed?` pendant le retrait de « ${label(removed.name)} »`:''} : réessayez.`;
    case 'forbidden':return 'Seul le MJ de la partie peut faire cela.';
    case 'rules_unavailable':case 'service_unavailable':return 'Les règles ou les fiches ne répondent pas pour le moment : réessayez dans un instant.';
    case 'rate_limited':return 'Trop de demandes d’un coup : attendez quelques secondes.';
    default:return `La table a refusé cette action (${refusal.code}).`;
  }
}

export function RefusalNote({table,types}:{table:Table;types:string[]}){
  const refusal=table.game.refusal;
  if(!refusal||!types.includes(refusal.type))return null;
  return <p className="refusal" role="alert">{refusalText(refusal,table.game.snapshot!.tokens)} <button className="quiet small" onClick={()=>table.game.setRefusal(null)}>Fermer</button></p>;
}

/** « Retirer » un pion, après confirmation : il disparaît de tous les écrans (et de l'initiative en combat). */
export function RemoveToken({table,token}:{table:Table;token:Token}){
  const name=label(token.name);
  return <button className="quiet small" aria-label={'Retirer '+name} onClick={()=>{
    if(!window.confirm(`Retirer « ${name} » de la carte ?\nLe pion disparaît de tous les écrans${table.game.snapshot!.combat?' et de l’initiative':''}.`))return;
    table.game.send('token.delete',{operation_id:op(),expected_version:table.game.snapshot!.version,token_id:token.id.slice(6)});}}>Retirer</button>;
}

export function CombatLauncher({table,previous}:{table:Table;previous:Mode}){
  const snapshot=table.game.snapshot!,tokens=snapshot.tokens,fighting=snapshot.phase==='combat';
  const send=(type:string,payload:Record<string,unknown>)=>table.game.send(type,{operation_id:op(),expected_version:snapshot.version,...payload});
  const [readiness,setReadiness]=useState<Record<string,Readiness>|null>(null),[unchecked,setUnchecked]=useState(false);
  const [chosen,setChosen]=useState<Record<string,boolean>>({});
  const [ended,setEnded]=useState(false);
  const roster=tokens.map(t=>t.id+'='+t.source_ref).join('|');
  useEffect(()=>{
    if(fighting||!tokens.length)return;
    let active=true;
    api(table.base+'/combat/readiness').then(value=>{if(active){setReadiness(Object.fromEntries(value.items.map((i:Readiness)=>[i.token_id,i])));setUnchecked(false);}})
      .catch(()=>{if(active){setReadiness(null);setUnchecked(true);}});
    return()=>{active=false;};
  },[roster,fighting,table.base]);  // eslint-disable-line react-hooks/exhaustive-deps
  const [was,setWas]=useState(fighting);
  if(was!==fighting){setWas(fighting);if(!fighting)setEnded(true);else setEnded(false);}
  // Seul un pion sans statistiques est décoché d'office ; une fiche injoignable est signalée mais reste cochée.
  const checked=(t:Token)=>chosen[t.id]??readiness?.[t.id]?.reason!=='insufficient_data';
  const selected=tokens.filter(checked);
  const back=<button className={ended?'':'secondary'} onClick={()=>send('mode.set',{mode:previous})}>Revenir en {MODES[previous].label.toLowerCase()}</button>;
  if(fighting)return <section className="panel combat-launcher" aria-label="Combat">
    <div className="section-title"><h2>Combat en cours</h2><span>Round {snapshot.combat?.round}</span></div>
    <div className="controls"><button onClick={()=>send('combat.next',{})}>Tour suivant</button><button className="quiet" onClick={()=>send('combat.end',{})}>Terminer le combat</button></div>
    <RefusalNote table={table} types={['combat.next','combat.end','token.delete']}/>
    <details className="participants-fighting"><summary className="small">Pions sur la carte ({tokens.length})</summary>
      <ul className="list participants">{tokens.map(t=><li key={t.id} className={t.visibility==='gm'?'hidden':''}><span>{label(t.name)} <small>{snapshot.combat?.order.some(e=>e.token_id===t.id)?'· au combat':'· hors combat'}{t.visibility==='gm'?' · caché':''}</small></span>
        <RemoveToken table={table} token={t}/></li>)}</ul></details>
  </section>;
  return <section className="panel combat-launcher" aria-label="Lancer le combat">
    <div className="section-title"><h2>{ended?'Combat terminé':'Qui combat ?'}</h2><span>{ended?'':'Cochez les participants'}</span></div>
    {ended&&<p role="status" className="controls">Le combat est fini. {back}</p>}
    {tokens.length?<ul className="list participants">{tokens.map(t=>{const state=readiness?.[t.id];const blocked=state&&!state.ready;
      return <li key={t.id} className={t.visibility==='gm'?'hidden':''}>
        <label className="check"><input type="checkbox" checked={checked(t)} onChange={e=>setChosen({...chosen,[t.id]:e.target.checked})}/>
          <span>{label(t.name)} {t.visibility==='gm'&&<small>· caché</small>}
            {blocked&&<small className="not-ready"> · ⚠ {state!.reason==='insufficient_data'?'sans statistiques de combat : ne peut pas combattre':'fiche injoignable pour le moment'}</small>}</span></label>
        <RemoveToken table={table} token={t}/></li>;})}</ul>
      :<p className="muted">Aucun pion sur la carte : placez les combattants en exploration.</p>}
    {unchecked&&<p className="muted small">Vérification des statistiques impossible pour le moment : la table le dira au lancement.</p>}
    <div className="controls"><button disabled={!selected.length} onClick={()=>{setEnded(false);send('combat.start',{token_ids:selected.map(t=>t.id)});}}>Lancer l’initiative{tokens.length?` (${selected.length})`:''}</button>{!ended&&back}</div>
    <RefusalNote table={table} types={['combat.start','token.delete']}/>
  </section>;
}
