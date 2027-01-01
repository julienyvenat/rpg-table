/** CB-DA-3: turn order across the top — portraits in order, the active combatant in a large gold hexagon, round counter. */
import {useEffect,useRef,useState} from 'react';
import type {Snapshot,Token} from '../types';
import {useSettled} from '../hooks/useSettled';

export const initials=(name:string)=>name.split(/\s+/).filter(Boolean).slice(0,2).map(part=>part[0]!.toUpperCase()).join('')||'?';
// A spotted creature nobody identified: players only receive « Créature inconnue », never a portrait (CB-DA-4).
export const unidentified=(token?:Token)=>Boolean(token&&token.identified===false&&!token.source_ref.startsWith('characters:'));
export const Shade=()=><svg className="shade" viewBox="0 0 40 40" aria-hidden="true"><path d="M20 5c-5.5 0-9 4.6-9 10.2 0 3.4 1.4 6.2 3.4 8-4.9 1.6-8.4 5.9-8.4 11.8h28c0-5.9-3.5-10.2-8.4-11.8 2-1.8 3.4-4.6 3.4-8C29 9.6 25.5 5 20 5z"/></svg>;

export function tokenName(token:Token|undefined,lang:'en'|'fr'){return token?.name?.[lang]||token?.name?.fr||token?.name?.en||'Combattant caché';}

/** Round portrait (initials without one), or the silhouette of an unidentified creature. */
export function Portrait({token,session,lang,gm=false}:{token?:Token;session:string;lang:'en'|'fr';gm?:boolean}){
  const match=/^media:asset\/([0-9a-f-]{36})$/.exec(token?.asset_ref||''),settled=useSettled();
  // The GM always sees the creature itself; players' copy carries neither its name nor its portrait anyway.
  if(unidentified(token)&&!gm)return <Shade/>;
  return match&&settled?<img src={`/api/v1/sessions/${session}/assets/${match[1]}/file`} alt="" decoding="async" fetchPriority="low"/>:<span className="initials">{initials(tokenName(token,lang))}</span>;
}

export function InitiativeBar({snapshot,subject,lang,session,gm=false,compact=false}:{snapshot:Snapshot;subject:string;lang:'en'|'fr';session:string;gm?:boolean;compact?:boolean}){
  const combat=snapshot.combat,list=useRef<HTMLOListElement>(null),[open,setOpen]=useState<string|null>(null);
  useEffect(()=>{list.current?.querySelector('.active')?.scrollIntoView({block:'nearest',inline:'center',behavior:'smooth'});},[combat?.active_token_id,combat?.round]);
  if(!combat)return null;
  const tokens=new Map(snapshot.tokens.map(token=>[token.id,token]));
  const active=combat.active_token_id?tokens.get(combat.active_token_id):undefined;
  const mine=active&&active.owner_sub===subject&&active.source_ref.startsWith('characters:');
  const name=(token?:Token)=>tokenName(token,lang);
  // Téléphone (YVE-553) : une rangée d'hexagones dans l'ordre du combat ; un toucher en donne le détail.
  if(compact){
    const detail=combat.order.find(e=>e.token_id===open),shownToken=detail?tokens.get(detail.token_id):undefined;
    return <section className="initiative-bar hex-row" aria-label="Ordre d’initiative">
      <div className="initiative-head">
        <span className="round">Round {combat.round}</span>
        <strong className={mine?'your-turn':''}>{mine?'À vous de jouer !':active?`${name(active)} joue`:'Un combattant caché agit'}</strong>
      </div>
      <ol ref={list} className="initiative-list">{combat.order.map((entry,index)=>{const token=tokens.get(entry.token_id),isActive=entry.token_id===combat.active_token_id;
        const kind=token?.source_ref?.startsWith('characters:')?'ally':'foe',own=token?.owner_sub===subject&&kind==='ally';
        return <li key={entry.token_id} className={['combatant',kind,isActive?'active':'',own?'own':'',unidentified(token)?'unknown':''].filter(Boolean).join(' ')} aria-current={isActive?'true':undefined}>
          <button type="button" className="hex-button" aria-pressed={open===entry.token_id} aria-label={`${index+1}. ${name(token)}${own?' (vous)':''}${isActive?', joue maintenant':''}`}
            onClick={()=>setOpen(open===entry.token_id?null:entry.token_id)}>
            <span className="avatar da-hex-frame"><Portrait token={token} session={session} lang={lang} gm={gm}/></span>
            <span className="who sr-only">{name(token)}{own&&<em> · vous</em>}</span></button></li>;})}</ol>
      {detail&&<p className="hex-detail" role="status"><strong>{name(shownToken)}</strong>{tokens.get(detail.token_id)?.owner_sub===subject&&' · vous'} · initiative {detail.initiative}
        {detail.token_id===combat.active_token_id?' · joue maintenant':''}</p>}
    </section>;
  }
  return <section className="initiative-bar" aria-label="Ordre d’initiative">
    <div className="initiative-head">
      <span className="round">Round {combat.round}</span>
      <strong className={mine?'your-turn':''}>{mine?'À vous de jouer !':active?`${name(active)} joue`:'Un combattant caché agit'}</strong>
    </div>
    <ol ref={list} className="initiative-list">
      {combat.order.map((entry,index)=>{const token=tokens.get(entry.token_id),isActive=entry.token_id===combat.active_token_id;
        const kind=token?.source_ref?.startsWith('characters:')?'ally':'foe',own=token?.owner_sub===subject&&kind==='ally';
        return <li key={entry.token_id} className={['combatant',kind,isActive?'active':'',own?'own':'',token?.visibility==='gm'?'secret':'',unidentified(token)?'unknown':''].filter(Boolean).join(' ')} aria-current={isActive?'true':undefined}>
          <span className="order">{index+1}</span>
          <span className={'avatar'+(isActive?' da-hex-frame':'')}><Portrait token={token} session={session} lang={lang} gm={gm}/></span>
          <span className="who">{name(token)}{own&&<em> · vous</em>}{token?.visibility==='gm'&&<em> · caché</em>}{gm&&unidentified(token)&&<em> · non identifié</em>}</span>
          <span className="score" title="Initiative">{entry.initiative}</span>
        </li>;})}
    </ol>
  </section>;
}
