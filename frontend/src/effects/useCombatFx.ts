/** Plays the server's combat visual effects (`fx.played`, CDC Effets visuels, lot 2) on a battlemap.
 * Presentation only: the cues are already planned and filtered for this screen (EV-13). */
import {useRef} from 'react';
import type {MutableRefObject} from 'react';
import type {Event} from '../types';
import type {MapElement} from '../components/BattleMap';
import {useFreshEvents} from '../fx';
import type {Cue,Engine,Host} from './engine';

type Effects=typeof import('./engine');
// Its own bundle (PixiJS): only screens that show an effect download it.
const BUNDLE='/static/play/effects.js';
let loading:Promise<Effects>|null=null;
export function loadEffects(){return loading||=(import(BUNDLE) as Promise<Effects>).catch(error=>{loading=null;throw error;});}

const engines=new Map<HTMLElement,{key:string;engine:Promise<Engine>}>();
async function engineFor(host:Host,feel:boolean){
  // A closed map (the phone's « Voir la carte ») gives its WebGL context back.
  for(const [board,item] of engines)if(!board.isConnected){engines.delete(board);item.engine.then(old=>old.destroy()).catch(()=>{});}
  const key=`${host.columns}x${host.rows}x${host.cell}`,known=engines.get(host.board);
  if(known?.key===key)return known.engine;
  if(known)known.engine.then(old=>old.destroy()).catch(()=>{});
  const engine=loadEffects().then(effects=>effects.createEngine(host,{feel}));
  engines.set(host.board,{key,engine});
  engine.catch(()=>{if(engines.get(host.board)?.engine===engine)engines.delete(host.board);});
  return engine;
}

/** `reduced`: « Réduire les animations », this screen's or the GM's for the whole table (lot 5). */
type Options={enabled:boolean;feel:boolean;reduced?:boolean;busy?:()=>boolean};
const sleep=(ms:number)=>new Promise(resolve=>setTimeout(resolve,ms));
export async function playOn(map:MapElement|null,cues:Cue[],options:Options){
  try{
    // EV-6: never before the dice. The tray gets the rolls first (one render), then shows them one by one (about
    // 3.3 s each); the effect waits until the last is revealed, 15 s at most.
    await sleep(100);
    for(let waited=0;options.busy?.()&&waited<15000;waited+=100)await sleep(100);
    const host=map?.fxHost?.();
    if(!host)return null;
    const engine=await engineFor(host,options.feel);
    engine.feel=options.feel;engine.reduced=options.reduced===true;
    engine.play(cues);
    return engine;
  }catch{return null;}  // an effect in error is ignored, never the turn (§7)
}

export function useCombatFx(events:Event[],ready:boolean,map:MutableRefObject<MapElement|null>,options:Options){
  const current=useRef(options);current.current=options;
  useFreshEvents(events,ready,event=>{
    if(event.type!=='fx.played'||!current.current.enabled)return;
    const cues=event.payload?.cues;
    if(Array.isArray(cues)&&cues.length)void playOn(map.current,cues,current.current);
  });
}
