/** CB-DA-5 and CB-DA-6: the action pips of the campaign's rules module (three diamonds Action / Bonus / Réaction in 5e),
 *  greyed once used, movement left in metres and the large hexagonal « Fin du tour » button. The number, name and timing
 *  of the pips come from the module (SR-12); their shapes and colours stay those of the charter (SR-13). The table keeps
 *  what was used; this panel only shows and asks. */
import type {Snapshot,Token} from '../types';
import type {RulesModule} from '../hooks/useRulesModule';
import {tokenName} from './InitiativeBar';

// Charter look by position; a pip usable at any time takes the reaction edge.
const LOOKS=[['⚔',''],['✦','da-bonus-edge']] as const,ANY_TIME=['↺','da-reaction-edge'] as const;
// The rules engine's metre: 0.3 m per foot (5 ft = 1,5 m, one square of the grid).
export const metres=(ft:number)=>Math.round(ft*0.3*10)/10;
export const shown=(m:number)=>m.toLocaleString('fr-FR',{maximumFractionDigits:1})+' m';

export function TurnEconomy({snapshot,token,lang,module,editable=false,titled=false,compact=false,send,onEndTurn}:{snapshot:Snapshot;token?:Token;lang:'en'|'fr';module:RulesModule;editable?:boolean;titled?:boolean;compact?:boolean;
    send?:(type:string,payload:Record<string,unknown>)=>unknown;onEndTurn?:()=>void}){
  const combat=snapshot.combat;
  const entry=combat?.order.find(e=>e.token_id===token?.id);
  if(!combat||!token||!entry)return null;
  const active=combat.active_token_id===token.id,spent=combat.spent?.[token.id]||[];
  const speed=metres(Number(entry.walk_speed_ft)||0),left=Math.max(0,metres((Number(entry.walk_speed_ft)||0)-(active?Number(combat.moved_ft)||0:0)));
  return <section className={'turn-economy'+(active?' active':'')+(compact?' compact':'')} aria-label={`Ressources de ${tokenName(token,lang)}`}>
    {titled&&<strong className="whose">{tokenName(token,lang)}</strong>}
    {module.per_turn.length>0&&<div className="economy" role="group" aria-label="Économie d’action">
      {module.per_turn.flatMap((pip,index)=>{const [glyph,edge]=pip.timing==='any_time'?ANY_TIME:LOOKS[Math.min(index,LOOKS.length-1)];
        const usedCount=spent.filter(r=>r===pip.id).length,can=editable&&Boolean(send)&&(pip.timing==='any_time'||active);
        return Array.from({length:pip.count},(_,n)=>{const used=n<usedCount,name=pip.count>1?`${pip.label} ${n+1}`:pip.label;
          return <button key={`${pip.id}-${n}`} type="button" className={'resource'+(used?' used':'')} aria-pressed={used} disabled={!can}
            aria-label={`${name}${used?' utilisée':' disponible'}`} onClick={()=>send?.('combat.spend',{token_id:token.id.slice(6),resource:pip.id,used:!used})}>
            <span className={['da-diamond',edge,used?'da-used':''].filter(Boolean).join(' ')} aria-hidden="true">{glyph}</span><span className="name">{pip.label}</span>
          </button>;});})}
    </div>}
    {(!compact||active)&&<div className="move-left" title={compact?module.movement?.label:undefined}><span className="da-label" aria-hidden={compact||undefined}>{compact?'➜':module.movement?.label||'Déplacement'}</span>
      {/* Une ligne : le nom du déplacement donné par le module (« Marcher rapidement (1 action) ») est celui du compteur et de l'infobulle. */}
      <span className="meter" role="meter" aria-label={compact&&module.movement?.label?module.movement.label:'Déplacement restant'} aria-valuemin={0} aria-valuemax={speed} aria-valuenow={left}><span style={{width:`${speed?Math.min(100,left/speed*100):0}%`}}/></span>
      <strong>{compact?shown(left):`${shown(left)} / ${shown(speed)}`}</strong></div>}
    {onEndTurn&&(!compact||active)&&<button className={compact?'end-turn quiet':'end-turn da-button da-hex da-primary'} disabled={!active} onClick={onEndTurn}>Fin du tour</button>}
  </section>;
}

/** Une réaction (rythme « à tout moment » du module) encore disponible : texte pour l'écran hors de son tour. */
export function reactionLeft(snapshot:Snapshot,token:Token|undefined,module:RulesModule){
  const pip=module.per_turn.find(p=>p.timing==='any_time');
  if(!pip||!token)return null;
  return {label:pip.label,left:pip.count-(snapshot.combat?.spent?.[token.id]||[]).filter(r=>r===pip.id).length};
}
