/** Remplaçant de l'hôte (CDC Messages d'erreur guidés, lot 3, ME-15, ME-16). L'hôte s'est déconnecté : la partie
 * continue, tout le monde le lit ; celui qui tient ses boutons (désigné au hub, sinon le premier joueur arrivé) reçoit
 * ceux de « Le MJ IA ne répond plus », sauf « Reprendre en MJ humain », réservé à un MJ. Ils reviennent à l'hôte à son
 * retour (la table cesse de nommer un remplaçant). */
import type {Table} from '../hooks/useTable';
import {GuidedMessage} from './GuidedMessage';
import {useAiControl} from './HostConsole';
import {useGmSilence} from '../guided/gmSilence';

export function HostStandIn({table}:{table:Table}){
  const control=useAiControl(table);
  const silence=useGmSilence(table.game.events);
  const standIn=table.game.standIn;
  if(!standIn||!table.context)return null;
  const mine=standIn===table.context.subject;
  // Mêmes cas que la console de l'hôte : tour échoué, coupé par le délai de la table, ou qui tarde depuis trop longtemps.
  const last=[...table.game.events].reverse().find(e=>e.type.startsWith('agent.')||e.type.startsWith('action.'));
  const cut=last?.type==='action.cancelled'&&!last.payload?.cancel_requested;
  const silent=mine&&table.context.gm_type==='ai'&&control.controller!=='human'&&(last?.type==='agent.error'||cut||silence==='gm_silent');
  const retry=async()=>{if(await table.mutate('/prepare',{lang:table.lang}))await table.refresh().catch(()=>{});};
  const relief=()=>void table.mutate('/console/relief/announce',{});
  return <div className="host-stand-in">
    <GuidedMessage id="host_away" lang={table.lang} host={mine}/>
    {silent&&<GuidedMessage id="gm_silent" lang={table.lang} host busy={table.busy} actions={{retry,relief}}/>}
  </div>;
}
