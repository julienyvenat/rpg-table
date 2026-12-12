/** Message guidé dans la charte : dans l'univers (police de narration, ME-1) ou clair (ME-2) ; boutons pour l'hôte seul (ME-4, ME-5). */
import {actionLabel,guidedCase,guidedText} from '../guided/messages';
import type {CaseId,HostAction,Lang,Tone} from '../guided/messages';

export type Handlers=Partial<Record<HostAction,()=>void>>;

/** `actions` : commandes que cet écran sait exécuter ; un bouton n'apparaît que si l'hôte peut vraiment s'en servir. */
export function GuidedMessage({id,lang,host=false,tone,actions={},busy=false,onClose,className=''}:{id:CaseId;lang:Lang;host?:boolean;tone?:Tone|null;actions?:Handlers;busy?:boolean;onClose?:()=>void;className?:string}){
  const {register,actions:offered}=guidedCase(id);
  const buttons=host?offered.filter(a=>actions[a]):[];
  const universe=register==='universe';
  return <div className={`guided guided-${register} ${className}`.trim()} data-case={id} role={universe?'status':'alert'} aria-live={universe?'polite':'assertive'}>
    <p className={universe?'da-story':''}>{guidedText(id,lang,{host,tone})}</p>
    {(buttons.length>0||onClose)&&<div className="guided-actions">
      {buttons.map(a=><button key={a} type="button" className="da-button" disabled={busy} onClick={actions[a]}>{actionLabel(a,lang)}</button>)}
      {onClose&&<button type="button" className="quiet small" onClick={onClose}>{lang==='en'?'Close':'Fermer'}</button>}
    </div>}
  </div>;
}
