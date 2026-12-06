import type {Event} from '../types';
import type {Table} from '../hooks/useTable';

/** FIP-21 à FIP-23 : qui fait tourner le MJ IA (façon, modèle, clé ou abonnement de qui) et à qui partent les échanges ;
 * jamais un montant. Le contexte du hub au départ, puis chaque relève annoncée par la table (lot 4). */
export type AiProvider={mode:'claude_api'|'openrouter'|'claude_subscription';model:string|null;model_name?:string|null;member:string|null;recipient:'anthropic'|'openrouter'};
type Lang='fr'|'en';
const RECIPIENTS={anthropic:'Anthropic',openrouter:'OpenRouter'};
const TEXT={
  fr:{key:(model:string,who:string)=>`MJ IA : ${model}, clé de ${who}`,subscription:(who:string)=>`MJ IA : Claude, abonnement de ${who}`,
    warning:(to:string)=>`Les échanges de la partie sont envoyés à ${to}.`,
    reliefKey:(who:string)=>`Le MJ IA continue avec la clé de ${who}.`,reliefClaude:(who:string)=>`Le MJ IA continue avec l’abonnement Claude de ${who}.`,
    reliefHuman:'Le MJ IA s’arrête : l’hôte reprend la main.',label:'Relève du MJ IA'},
  en:{key:(model:string,who:string)=>`AI GM: ${model}, ${who}’s key`,subscription:(who:string)=>`AI GM: Claude, ${who}’s subscription`,
    warning:(to:string)=>`The game’s exchanges are sent to ${to}.`,
    reliefKey:(who:string)=>`The AI GM continues with ${who}’s key.`,reliefClaude:(who:string)=>`The AI GM continues with ${who}’s Claude subscription.`,
    reliefHuman:'The AI GM stops: the host takes over.',label:'AI GM relief'},
};

export function useAiProvider(table:Table):AiProvider|null{
  const initial=((table.context as any)?.ai_provider??null) as AiProvider|null;
  const events=table.game.events;
  const index=events.map(e=>e.type).lastIndexOf('ai.provider_relief');
  if(index<0)return initial;
  const p=events[index].payload;
  // Le MJ IA interne reprend après un passage de main : gm-agents repart du fournisseur choisi au hub.
  const back=p.outcome!=='key'&&events.slice(index+1).some(e=>(e.type==='console.resumed'||e.type==='console.driver')&&e.payload.driver!=='claude');
  if(back)return ((table.context as any)?.ai_provider_chosen??null) as AiProvider|null;
  return p.outcome==='human'?null:{mode:p.mode,model:p.model??null,model_name:p.model_name??null,member:p.member??null,recipient:p.recipient==='openrouter'?'openrouter':'anthropic'};
}

/** Ligne affichée à tous les joueurs pendant la partie (le salon du hub montre la même chose avant la partie). */
export function AiProviderLine({provider,lang}:{provider:AiProvider|null;lang:Lang}){
  if(!provider)return null;
  const t=TEXT[lang],who=provider.member||'?';
  const name=provider.mode==='claude_subscription'?t.subscription(who):t.key(provider.model_name||provider.model||'',who);
  return <p className="muted small ai-provider" role="note">{name} · {t.warning(RECIPIENTS[provider.recipient])}</p>;
}

/** FIP-18 : l'annonce de la relève dans le récit, sans montant ni raison. */
export function reliefText(event:Event,lang:Lang){
  const t=TEXT[lang],p=event.payload,who=String(p.member||'?');
  return p.outcome==='human'?t.reliefHuman:p.outcome==='claude'?t.reliefClaude(who):t.reliefKey(who);
}
export const reliefLabel=(lang:Lang)=>TEXT[lang].label;
