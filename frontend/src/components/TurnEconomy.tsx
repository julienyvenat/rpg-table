/** CB-DA-5 and CB-DA-6: action, bonus action and reaction as three diamonds greyed once used, movement left in metres
 *  and the large hexagonal « Fin du tour » button. The table keeps what was used; this panel only shows and asks. */
import type {Snapshot,Token} from '../types';
import {tokenName} from './InitiativeBar';

const RESOURCES=[['action','Action','⚔',''],['bonus','Bonus','✦','da-bonus-edge'],['reaction','Réaction','↺','da-reaction-edge']] as const;
// The rules engine's metre: 0.3 m per foot (5 ft = 1,5 m, one square of the grid).
export const metres=(ft:number)=>Math.round(ft*0.3*10)/10;
export const shown=(m:number)=>m.toLocaleString('fr-FR',{maximumFractionDigits:1})+' m';

export function TurnEconomy({snapshot,token,lang,editable=false,titled=false,send,onEndTurn}:{snapshot:Snapshot;token?:Token;lang:'en'|'fr';editable?:boolean;titled?:boolean;
    send?:(type:string,payload:Record<string,unknown>)=>unknown;onEndTurn?:()=>void}){
  const combat=snapshot.combat;
  const entry=combat?.order.find(e=>e.token_id===token?.id);
  if(!combat||!token||!entry)return null;
  const active=combat.active_token_id===token.id,spent=new Set(combat.spent?.[token.id]||[]);
  const speed=metres(Number(entry.walk_speed_ft)||0),left=Math.max(0,metres((Number(entry.walk_speed_ft)||0)-(active?Number(combat.moved_ft)||0:0)));
  return <section className={'turn-economy'+(active?' active':'')} aria-label={`Ressources de ${tokenName(token,lang)}`}>
    {titled&&<strong className="whose">{tokenName(token,lang)}</strong>}
    <div className="economy" role="group" aria-label="Économie d’action">
      {RESOURCES.map(([key,label,glyph,edge])=>{const used=spent.has(key),can=editable&&Boolean(send)&&(key==='reaction'||active);
        return <button key={key} type="button" className={'resource'+(used?' used':'')} aria-pressed={used} disabled={!can}
          aria-label={`${label}${used?' utilisée':' disponible'}`} onClick={()=>send?.('combat.spend',{token_id:token.id.slice(6),resource:key,used:!used})}>
          <span className={['da-diamond',edge,used?'da-used':''].filter(Boolean).join(' ')} aria-hidden="true">{glyph}</span><span className="name">{label}</span>
        </button>;})}
    </div>
    <div className="move-left"><span className="da-label">Déplacement</span>
      <span className="meter" role="meter" aria-label="Déplacement restant" aria-valuemin={0} aria-valuemax={speed} aria-valuenow={left}><span style={{width:`${speed?Math.min(100,left/speed*100):0}%`}}/></span>
      <strong>{shown(left)} / {shown(speed)}</strong></div>
    {onEndTurn&&<button className="end-turn da-button da-hex da-primary" disabled={!active} onClick={onEndTurn}>Fin du tour</button>}
  </section>;
}
