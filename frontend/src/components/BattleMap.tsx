/** React adapter of AIGM's BattleMap; reusable authoritative map component owns pan/zoom, effects and fog drawing. */
import {createElement,useEffect,useMemo,useRef} from 'react';
import type {MutableRefObject} from 'react';
import type {Snapshot} from '../types';
import type {DrawingFeed,MeasureFeed,ZoneFeed} from '../hooks/useGameWebSocket';
import {useFog} from '../effects/useFog';
import {partyCells} from '../effects/cells';
export type MapElement=HTMLElement&{snapshot:Snapshot;role:string;subject:string;sessionId:string;lang:string;view:string;fx:boolean;placement:any;conditions:Record<string,unknown>;roundSeconds:number|null;confirm:(message:string)=>void;flash:(tokenId:string,text:string,tone?:string)=>boolean;
  fxHost:()=>import('../effects/engine').Host|null;
  zonePreview:(payload:any)=>void;ruler:{measure_id:string}|null;measureShow:(measure:any)=>void;measureClear:(id:string)=>void;clearRuler:()=>void;zoneStatus:(status:any)=>void;clearZones:()=>void;clearArrows:()=>void;finishPlacement:()=>void;
  drawTool:DrawTool|null;pointing:boolean;drawingColor:()=>string|null;pointerShow:(pointer:any)=>void;drawingShow:(drawing:any,live?:boolean)=>void;drawingClear:(id:string)=>void};
export type DrawTool={tool:'pointer'|'freehand'|'line'|'arrow'|'circle';visibility?:'shared'|'private'};
export type DrawGesture={kind:'pointer'|'stroke'|'done';detail:any};
export function BattleMap({snapshot,session,subject,role,lang,move,view='default',readonly=false,fog,terrain,fx=false,handle,zones,placement,onDraft,onStop,conditions,roundSeconds=null,reveal,remove,door,clouds=true,measures,ruler,onMeasure,drawings,drawTool=null,onDraw}:{snapshot:Snapshot;session:string;subject:string;role:string;lang:'en'|'fr';move:(value:any)=>void;view?:'default'|'tv';readonly?:boolean;fog?:(value:any)=>void;terrain?:(value:any)=>void;fx?:boolean;handle?:MutableRefObject<MapElement|null>;
  zones?:ZoneFeed;placement?:any;onDraft?:(value:any)=>void;onStop?:(value:any)=>void;conditions?:Record<string,unknown>;roundSeconds?:number|null;reveal?:(value:any)=>void;remove?:(value:any)=>void;door?:(wall:string)=>void;clouds?:boolean;
  measures?:MeasureFeed;ruler?:{measure_id:string;result?:unknown}|null;onMeasure?:(value:{measure_id:string;points:{x:number;y:number}[];stop:boolean})=>void;
  drawings?:DrawingFeed;drawTool?:DrawTool|null;onDraw?:(gesture:DrawGesture)=>void}){
  const element=useRef<MapElement|null>(null);
  // Zones d'effet: live frames of the room (ZE-4), and this device's own template while placing (ZE-2).
  useEffect(()=>{const map=element.current;if(!map||!zones)return;return zones.subscribe(frame=>{if(frame.state==='reset')map.clearZones();else map.zonePreview(frame);});},[zones]);
  // CDC Mesure des distances, lot 1: rulers shared by the room (MD-9), and this device's own ruler (MD-1, MD-2).
  useEffect(()=>{const map=element.current;if(!map||!measures)return;const stop=measures.subscribe(change=>{if(change.kind==='shared')map.measureShow(change.measure);else map.measureClear(change.id);});return()=>{stop();map.measureClear('*');};},[measures]);
  useEffect(()=>{const map=element.current;if(!map)return;map.ruler=ruler?{measure_id:ruler.measure_id}:null;if(ruler?.result)map.measureShow(ruler.result);},[ruler]);
  useEffect(()=>{const map=element.current;if(!map||!onMeasure)return;const draft=(event:any)=>onMeasure({...event.detail,stop:false}),stop=(event:any)=>onMeasure({...event.detail,stop:true});
    map.addEventListener('measure-draft',draft);map.addEventListener('measure-stop',stop);return()=>{map.removeEventListener('measure-draft',draft);map.removeEventListener('measure-stop',stop);};},[onMeasure]);
  // CDC Dessin et pointeur, lot 0: pointers and drawings of the room (DP-1, DP-6), and this device's tool (DP-5).
  useEffect(()=>{const map=element.current;if(!map||!drawings)return;map.drawingColor=()=>drawings.color;const stop=drawings.subscribe(change=>{
    if(change.kind==='pointer')map.pointerShow(change.pointer);else if(change.kind==='stroke')map.drawingShow(change.drawing,true);
    else if(change.kind==='show')map.drawingShow(change.drawing);else map.drawingClear(change.id);});return()=>{stop();map.drawingClear('*');};},[drawings]);
  useEffect(()=>{const map=element.current;if(!map)return;map.drawTool=drawTool;map.pointing=Boolean(onDraw);},[drawTool,onDraw]);
  useEffect(()=>{const map=element.current;if(!map||!onDraw)return;const pointer=(event:any)=>onDraw({kind:'pointer',detail:event.detail}),stroke=(event:any)=>onDraw({kind:'stroke',detail:event.detail}),done=(event:any)=>onDraw({kind:'done',detail:event.detail});
    map.addEventListener('draw-pointer',pointer);map.addEventListener('draw-stroke',stroke);map.addEventListener('draw-done',done);
    return()=>{map.removeEventListener('draw-pointer',pointer);map.removeEventListener('draw-stroke',stroke);map.removeEventListener('draw-done',done);};},[onDraw]);
  useEffect(()=>{const map=element.current;if(!map||!onDraft)return;const listener=(event:any)=>onDraft(event.detail);map.addEventListener('zone-draft',listener);return()=>map.removeEventListener('zone-draft',listener);},[onDraft]);
  useEffect(()=>{const map=element.current;if(!map||!onStop)return;const listener=(event:any)=>onStop(event.detail);map.addEventListener('zone-stop',listener);return()=>map.removeEventListener('zone-stop',listener);},[onStop]);
  useEffect(()=>{const map=element.current;if(!map)return;map.role=role;map.subject=subject;map.sessionId=session;map.lang=lang;map.view=view;map.snapshot=snapshot;map.confirm(readonly?'':'État confirmé par la table');},[snapshot,role,subject,session,lang,view,readonly]);
  // Lot 7 (CDC Murs, portes, vision et éclairage) and DA lot 4: clouds, grey explored areas and shadows from the
  // server's vision or the lot 1 fog; the GM's are semi-transparent and may be switched off (`clouds`).
  const vision=snapshot?.vision as {cells?:string;light?:string}|undefined;
  // DA lot 4: what the party discovered (the lot 1 fog on a map without walls).
  const cells=useMemo(()=>partyCells(snapshot),[snapshot]);
  const region=snapshot?.mode==='exploration'&&snapshot.map.kind==='region';
  useFog(element,cells?{cells,light:vision?.light??null,sight:Boolean(vision?.cells),region}:null,{gm:role==='gm'&&view!=='tv',clouds},
    `${snapshot?.map.width}x${snapshot?.map.height}x${snapshot?.map.cell_size}`);
  useEffect(()=>{const map=element.current;if(map)map.placement=placement||null;},[placement,snapshot?.version]);
  useEffect(()=>{const map=element.current;if(map)map.fx=fx;},[fx]);
  // Condition names, effects and round length from the rules system (CDC États, ET-13).
  useEffect(()=>{const map=element.current;if(!map)return;map.roundSeconds=roundSeconds;map.conditions=conditions||{};},[conditions,roundSeconds]);
  useEffect(()=>{const map=element.current;if(!map||!reveal)return;const listener=(event:any)=>reveal(event.detail);map.addEventListener('condition-reveal',listener);return()=>map.removeEventListener('condition-reveal',listener);},[reveal]);
  useEffect(()=>{const map=element.current;if(!map||!remove)return;const listener=(event:any)=>remove(event.detail);map.addEventListener('condition-remove',listener);return()=>map.removeEventListener('condition-remove',listener);},[remove]);
  // Lot 5 (MV-20): a click on a door the player's character knows of.
  useEffect(()=>{const map=element.current as any;if(!map)return;map.doors=Boolean(door);if(!door)return;const listener=(event:any)=>door(event.detail.wall_id);map.addEventListener('door-use',listener);return()=>map.removeEventListener('door-use',listener);},[door]);
  useEffect(()=>{if(handle)handle.current=element.current;return()=>{if(handle)handle.current=null;};},[handle]);
  useEffect(()=>{const map=element.current;if(!map)return;const listener=(event:any)=>move(event.detail);map.addEventListener('token-move',listener);return()=>map.removeEventListener('token-move',listener);},[move]);
  // NAS fog painter: the GM draws hidden areas on the map itself (fog.update {fog:[…]}).
  useEffect(()=>{const map=element.current;if(!map||!fog)return;const listener=(event:any)=>fog(event.detail);map.addEventListener('fog-change',listener);return()=>map.removeEventListener('fog-change',listener);},[fog]);
  // Mesure des distances, lot 4 (MD-15): the GM draws difficult terrain on the map (terrain.update {difficult_terrain:[…]}).
  useEffect(()=>{const map=element.current;if(!map||!terrain)return;const listener=(event:any)=>terrain(event.detail);map.addEventListener('terrain-change',listener);return()=>map.removeEventListener('terrain-change',listener);},[terrain]);
  return createElement('rpg-battlemap',{ref:element,...(readonly?{readonly:''}:{})});
}
