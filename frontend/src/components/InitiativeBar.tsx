/** Turn order in the style of a tactics game, read from the authoritative combat snapshot. */
import {useEffect,useRef} from 'react';
import type {Snapshot} from '../types';

const initials=(name:string)=>name.split(/\s+/).filter(Boolean).slice(0,2).map(part=>part[0]!.toUpperCase()).join('')||'?';

export function InitiativeBar({snapshot,subject,lang,session}:{snapshot:Snapshot;subject:string;lang:'en'|'fr';session:string}){
  const combat=snapshot.combat,list=useRef<HTMLOListElement>(null);
  useEffect(()=>{list.current?.querySelector('.active')?.scrollIntoView({block:'nearest',inline:'center',behavior:'smooth'});},[combat?.active_token_id,combat?.round]);
  if(!combat)return null;
  const tokens=new Map(snapshot.tokens.map(token=>[token.id,token]));
  const active=combat.active_token_id?tokens.get(combat.active_token_id):undefined;
  const activeEntry=combat.order.find((entry:any)=>entry.token_id===combat.active_token_id);
  const speed=Number(activeEntry?.walk_speed_ft)||0,moved=Number(combat.moved_ft)||0;
  const mine=active&&active.owner_sub===subject&&active.source_ref.startsWith('characters:');
  const name=(token:any)=>token?.name?.[lang]||token?.name?.fr||token?.name?.en||'Combattant caché';
  const portrait=(token:any)=>{const match=/^media:asset\/([0-9a-f-]{36})$/.exec(token?.asset_ref||'');return match?`/api/v1/sessions/${session}/assets/${match[1]}/file`:null;};
  return <section className="initiative-bar" aria-label="Ordre d’initiative">
    <div className="initiative-head">
      <span className="round">Round {combat.round}</span>
      <strong className={mine?'your-turn':''}>{mine?'À vous de jouer !':active?`${name(active)} joue`:'Un combattant caché agit'}</strong>
      {active&&speed>0&&<span className="movement" title="Déplacement de ce tour">
        <span className="meter" role="meter" aria-label="Déplacement utilisé" aria-valuemin={0} aria-valuemax={speed} aria-valuenow={Math.min(moved,speed)}><span style={{width:`${Math.min(100,moved/speed*100)}%`}}/></span>
        {moved}/{speed} ft
      </span>}
    </div>
    <ol ref={list} className="initiative-list">
      {combat.order.map((entry:any,index:number)=>{const token=tokens.get(entry.token_id),src=portrait(token),isActive=entry.token_id===combat.active_token_id;
        const kind=token?.source_ref?.startsWith('characters:')?'ally':'foe',own=token?.owner_sub===subject&&kind==='ally';
        return <li key={entry.token_id} className={['combatant',kind,isActive?'active':'',own?'own':'',token?.visibility==='gm'?'secret':''].filter(Boolean).join(' ')} aria-current={isActive?'true':undefined}>
          <span className="order">{index+1}</span>
          <span className="avatar">{src?<img src={src} alt=""/>:initials(name(token))}</span>
          <span className="who">{name(token)}{own&&<em> · vous</em>}{token?.visibility==='gm'&&<em> · caché</em>}</span>
          <span className="score" title="Initiative">{entry.initiative}</span>
        </li>;})}
    </ol>
  </section>;
}
