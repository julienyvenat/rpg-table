/** NAS "video game" staging shared by the player and GM screens: settings, combat banners, staged dice,
 * effect bubbles on the map and scene cards. Presentation only: the table stays the authority. */
import {useRef,useState} from 'react';
import type {MutableRefObject,ReactNode} from 'react';
import {CombatBanner} from './CombatBanner';
import {DiceTray,useDiceTray} from './DiceTray';
import type {MapElement} from './BattleMap';
import {useFxSettings,useFreshEvents,playCue,effectLabels,tokenForTarget} from '../fx';
import type {FxSettings as Settings} from '../fx';
import type {Table} from '../hooks/useTable';
import {useCombatFx} from '../effects/useCombatFx';

export function useStaging(table:Table,names:Record<string,string>,mapHandle?:MutableRefObject<MapElement|null>){
  const {game,me,context}=table;
  const fx=useFxSettings();
  const [sceneCard,setSceneCard]=useState<{key:string;title:string}|null>(null);
  const nameOf=(subject:string)=>{if(subject===me?.subject)return 'Vous';const person=context?.participants.find(item=>item.subject===subject);if(!person)return 'À la table';if(person.role==='gm')return 'Le MJ';return names[person.character_ref||'']||'Un joueur';};
  const dice=useDiceTray(fx.visual,fx.sound,nameOf);
  useFreshEvents(game.events,game.connected&&Boolean(game.snapshot),event=>{
    if(event.type==='roll.result')dice.push(event);
    if(event.type==='agent.effect.applied'){const effect=effectLabels[event.payload?.data?.kind];const token=tokenForTarget(game.snapshot?.tokens||[],event.payload?.data?.target);if(effect&&token&&mapHandle?.current?.flash(token.id,effect.text,effect.tone))playCue(effect.cue,fx.sound);}
    if(event.type==='media.published'&&event.payload?.kind==='scene'){setSceneCard({key:event.event_id||String(event.seq),title:'Un nouveau décor se dévoile'});playCue('scene',fx.sound);}
  });
  // Combat visual effects (CDC Effets visuels, lot 2) on this screen's map, once the dice tray has shown its rolls (EV-6):
  // declared after the dice, so a roll and its effect arriving together reach the tray first.
  const queue=useRef(dice.queue),noMap=useRef<MapElement|null>(null);queue.current=dice.queue;
  useCombatFx(game.events,game.connected&&Boolean(game.snapshot),mapHandle||noMap,{enabled:fx.visual,feel:fx.feel,busy:()=>queue.current.some(item=>!item.revealed)});
  return {fx,dice,sceneCard};
}
export type StagingState=ReturnType<typeof useStaging>;

export function Staging({table,staging}:{table:Table;staging:StagingState}){
  return <><CombatBanner snapshot={table.game.snapshot} subject={table.me?.subject||''} lang={table.lang} sound={staging.fx.sound}/>
    <DiceTray queue={staging.dice.queue} setQueue={staging.dice.setQueue} sound={staging.fx.sound}/></>;
}

export function FxSettings({fx,children}:{fx:Settings;children?:ReactNode}){
  return <details className="fx-settings"><summary>Effets</summary><div className="fx-panel">
    <label className="check"><input type="checkbox" checked={fx.visual} onChange={event=>fx.setVisual(event.target.checked)}/>Animations de jeu</label>
    <label className="check"><input type="checkbox" checked={fx.feel} disabled={!fx.visual} onChange={event=>fx.setFeel(event.target.checked)}/>Tremblements et ralentis à l'impact</label>
    <label className="check"><input type="checkbox" checked={fx.sound} onChange={event=>fx.setSound(event.target.checked)}/>Bruitages (dés, combat)</label>{children}
    {/* CC BY-NC-SA 4.0 credit wherever the animations play (docs/visual-effects-assets.md). */}
    <a className="credits" href="/static/fx/jb2a/LICENSE-JB2A.txt" target="_blank" rel="noreferrer">Animations : JB2A (CC BY-NC-SA 4.0)</a></div></details>;
}
