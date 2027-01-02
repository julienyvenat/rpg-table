/** Small building blocks shared by the player, GM and TV screens. */
import {MODES,label} from '../modes';
import type {Character,Event,Mode,Snapshot,Token} from '../types';
export {Feed} from './Feed';
import type {Table} from '../hooks/useTable';
import {GuidedMessage} from './GuidedMessage';
import {caseFor} from '../guided/messages';

/** Tracés des icônes de mode (DA-2b) : livre, boussole, épées croisées. */
const MODE_ICONS:Record<Mode,string>={
  narration:'M4 6c3-1 6-1 8 1c2-2 5-2 8-1v12c-3-1-6-1-8 1c-2-2-5-2-8-1z M12 7v12',
  exploration:'M12 3a9 9 0 1 0 0.01 0z M12 6l2.5 6L12 18l-2.5-6z',
  combat:'M5 5l10 10 M19 5L9 15 M13 17l4-4 M7 13l4 4 M16 16l3 3 M8 16l-3 3',
};

/** Indicateur de mode : toujours en or, le mode se reconnaît à son icône et à son nom (DA-2b). */
export function ModePill({mode}:{mode:Mode}){
  return <span className="mode-pill da-mode" data-mode={mode} role="status" aria-live="polite">
    <span className="da-hex-frame" aria-hidden="true"><svg viewBox="0 0 24 24"><path d={MODE_ICONS[mode]}/></svg></span>
    <b className="da-mode-name">{MODES[mode].label}</b><span className="hint">{MODES[mode].hint}</span></span>;
}

export function Notice({table}:{table:Table}){
  const status=table.error||table.game.error;
  if(!status)return null;
  const id=caseFor(status);
  // La coupure a déjà son message clair (ConnectionLost) : pas de second message qui la contredit.
  if(id==='link_flicker'&&!table.game.connected&&table.game.snapshot)return null;
  return <GuidedMessage className="notice" id={id} lang={table.lang} tone={table.context?.guided_tone} onClose={()=>{table.setError('');table.game.setError('');}}/>;
}

/** ME-13 : la table était affichée et la liaison en direct tombe ; la reconnexion automatique tourne déjà. */
export function ConnectionLost({table}:{table:Table}){
  if(table.game.connected||!table.game.snapshot)return null;
  return <GuidedMessage className="connection-lost" id="connection_lost" lang={table.lang}/>;
}

/** Univers en texte seul : aucune règle n'est appliquée, chaque action passe par le MJ (renvoi au MJ). */
export function RulesAbsent({table,gm=false}:{table:Table;gm?:boolean}){
  const rules=table.context?.rules;
  if(!rules?.absent)return null;
  const system=rules.system?`« ${rules.system} »`:'de cet univers';
  return <div className="notice rules-absent" role="status">
    <strong>Règles absentes</strong> · Le système {system} n’est pas encore sur la plateforme : la table n’applique aucune règle.
    {gm?' Chaque action vous est renvoyée : vous tranchez dans « Renvoyé au MJ ».':' Le MJ tranche chaque action.'}
  </div>;
}

export function HpBar({character,compact=false,nameless=false}:{character:Character;compact?:boolean;nameless?:boolean}){
  const hp=character.hp,max=hp?.max||0,current=hp?.current??null;
  const ratio=max&&current!==null?Math.max(0,Math.min(1,current/max)):0;
  return <div className={'hp'+(compact?' compact':'')}>
    <div className="hp-head">{!nameless&&<strong>{character.name||'Personnage'}</strong>}<span>{current===null?'PV ?':`${current}${hp?.temp?` (+${hp.temp})`:''} / ${max||'?'} PV`}</span></div>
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
    {(snapshot.fog.hidden||[]).map((r,i)=><rect key={'h'+i} x={r.x} y={r.y} width={r.w} height={r.h} className="fogged"/>)}
    {pcs.map(t=><circle key={t.id} cx={t.x+t.size/2} cy={t.y+t.size/2} r={Math.max(.6,t.size/2)} className="pc"/>)}
  </svg>;
}

export const lastNarration=(events:Event[])=>{
  for(let i=events.length-1;i>=0;i--){const e=events[i];if(e.type==='narration.published'&&!e.payload.retracted||e.type==='recap.published')return e.payload.text as string;if(e.type==='agent.narration'&&!e.payload.retracted&&!e.payload.undone)return e.payload.data?.text as string;}
  return '';
};
