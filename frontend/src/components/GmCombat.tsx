/** YVE-555 (écrans simplifiés, lot 4), écran du MJ en combat, à droite : l'initiative avec les PV (un toucher sur ▾ ouvre le détail),
 *  l'économie du tour en cours, « Tour suivant » en bouton doré et « Fin du combat ». Les participants (retirer un pion) restent
 *  repliés dessous. Le MJ IA mène le combat de l'hôte : même carte, sans boutons. */
import {useState} from 'react';
import type {Table} from '../hooks/useTable';
import type {RulesModule} from '../hooks/useRulesModule';
import type {Character,Npc,Token} from '../types';
import {label,op} from '../modes';
import {TurnEconomy,metres,shown} from './TurnEconomy';
import {RefusalNote,RemoveToken} from './CombatLauncher';

const plain=(value:unknown)=>typeof value==='number'||typeof value==='string'?String(value):null;
const average=(value:unknown)=>plain(value)??(value&&typeof value==='object'?plain((value as {average?:unknown}).average):null);

/** Le bloc de statistiques d'un monstre (forme de rpg-rules : hp {average, formula}, ac, speed {walk…} en pieds) en une ligne lisible. */
export function statLine(stats:Record<string,any>|undefined,lang:'en'|'fr'){
  if(!stats)return '';
  const hp=average(stats.hp)??average(stats.hit_points),ac=plain(stats.ac)??plain(stats.armor_class),walk=Number(typeof stats.speed==='object'&&stats.speed?stats.speed.walk:stats.speed);
  return [hp&&`PV ${hp}`,ac&&`CA ${ac}`,walk>0&&`vitesse ${lang==='en'?`${walk} ft`:shown(metres(walk))}`].filter(Boolean).join(' · ');
}

/** Les PV d'un combattant : la fiche d'un personnage, ou le bloc de statistiques d'un ennemi (s'il en donne). */
function hitPoints(entry:{source_ref:string;token_id:string},characters:Character[],npcs:Npc[]){
  const pc=characters.find(c=>c.ref===entry.source_ref);
  if(pc?.hp)return pc.hp.current===null||pc.hp.current===undefined?'PV ?':`PV ${pc.hp.current}${pc.hp.temp?` (+${pc.hp.temp})`:''} / ${pc.hp.max??'?'}`;
  const stats=npcs.find(n=>n.token_id===entry.token_id)?.stats,value=stats?average(stats.hit_points)??average(stats.hp):null;
  return value?`PV ${value}`:'PV ?';
}

export function CombatCard({table,module,readonly=false}:{table:Table;module:RulesModule;readonly?:boolean}){
  const snapshot=table.game.snapshot!,combat=snapshot.combat,[open,setOpen]=useState<string|null>(null);
  const send=(type:string,payload:Record<string,unknown>)=>table.game.send(type,{operation_id:op(),expected_version:snapshot.version,...payload});
  if(!combat)return null;
  const tokens=new Map<string,Token>(snapshot.tokens.map(t=>[t.id,t])),characters=table.party?.characters||[],npcs=table.party?.npcs||[];
  const active=tokens.get(combat.active_token_id||'');
  return <section className="panel combat-card" aria-label="Combat en cours">
    <div className="section-title"><h2>Initiative</h2><span>Round {combat.round}</span></div>
    <ol className="initiative gm-initiative" aria-label="Ordre d’initiative">{combat.order.map(entry=>{
      const token=tokens.get(entry.token_id),pc=entry.source_ref.startsWith('characters:'),isActive=entry.token_id===combat.active_token_id,npc=npcs.find(n=>n.token_id===entry.token_id);
      const character=characters.find(c=>c.ref===entry.source_ref),details=open===entry.token_id;
      return <li key={entry.token_id} className={(isActive?'active ':'')+(pc?'ally ':'foe ')+(token?.visibility==='gm'?'hidden':'')}>
        <span className="score" title="Initiative">{entry.initiative}</span>
        <span className="who"><strong>{token?label(token.name):'?'}</strong>{isActive&&<small> · joue</small>}{token?.visibility==='gm'&&<small> · caché</small>}</span>
        <button type="button" className="quiet small hp-toggle" aria-expanded={details} aria-label={`${token?label(token.name):'Combattant'} : ${hitPoints(entry,characters,npcs)}, détail`}
          onClick={()=>setOpen(details?null:entry.token_id)}>{hitPoints(entry,characters,npcs)} ▾</button>
        {details&&<div className="combatant-detail small muted" role="group" aria-label="Détail du combattant">
          {character?.conditions?.length?<span>États : {character.conditions.map(c=>c.split('/').at(-1)).join(', ')}</span>:null}
          {statLine(npc?.stats,table.lang)&&<span>{statLine(npc?.stats,table.lang)}</span>}
          {!character?.conditions?.length&&!statLine(npc?.stats,table.lang)&&<span>Aucun détail de plus.</span>}</div>}
      </li>;})}</ol>
    <TurnEconomy snapshot={snapshot} token={active} lang={table.lang} module={module} editable={!readonly} titled send={send}/>
    {!readonly&&<div className="controls"><button type="button" className="quiet" onClick={()=>send('combat.end',{})}>Fin du combat</button>
      <button type="button" onClick={()=>send('combat.next',{})}>Tour suivant</button></div>}
    <RefusalNote table={table} types={['combat.next','combat.end','token.delete']}/>
    {!readonly&&<details className="participants-fighting"><summary className="small">Pions sur la carte ({snapshot.tokens.length})</summary>
      <ul className="list participants">{snapshot.tokens.map(t=><li key={t.id} className={t.visibility==='gm'?'hidden':''}><span>{label(t.name)} <small>{combat.order.some(e=>e.token_id===t.id)?'· au combat':'· hors combat'}{t.visibility==='gm'?' · caché':''}</small></span>
        <RemoveToken table={table} token={t}/></li>)}</ul></details>}
  </section>;
}
