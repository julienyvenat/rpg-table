/** Draws the server's vision on a battlemap (CDC Murs, portes, vision et éclairage, lot 7): clouds, grey explored
 * areas, shadows. Presentation only: `vision.cells` and `vision.light` are already what this screen may see. */
import {useEffect} from 'react';
import type {MutableRefObject} from 'react';
import type {MapElement} from '../components/BattleMap';
import {loadEffects} from './useCombatFx';
import type {Fog,FogOptions,FogView} from './fog';

const fogs=new Map<HTMLElement,{key:string;fog:Promise<Fog>}>();
function drop(board:HTMLElement){const item=fogs.get(board);fogs.delete(board);item?.fog.then(fog=>fog.destroy()).catch(()=>{});}

/** The board's fog layer, made again when the grid changes size; a closed map gives its WebGL context back. */
async function fogFor(map:MapElement,options:FogOptions){
  for(const board of [...fogs.keys()])if(!board.isConnected)drop(board);
  const host=map.fxHost?.();
  if(!host)return null;
  const key=`${host.columns}x${host.rows}x${host.cell}`,known=fogs.get(host.board);
  if(known?.key===key)return known.fog;
  if(known)drop(host.board);
  const fog=loadEffects().then(effects=>effects.createFog(host,options));
  fogs.set(host.board,{key,fog});
  fog.catch(()=>{if(fogs.get(host.board)?.fog===fog)fogs.delete(host.board);});
  return fog;
}

export function useFog(element:MutableRefObject<MapElement|null>,view:FogView|null,options:FogOptions){
  const {cells,light}=view||{cells:null,light:null};
  useEffect(()=>{
    const map=element.current;
    if(!map)return;
    const board=map.fxHost?.()?.board;
    // A map without walls: everything is visible, nothing to draw.
    if(!cells){if(board)drop(board);return;}
    let live=true;
    // Drawing in error never touches the game: the map stays as it is (the server already hid what must be).
    fogFor(map,options).then(fog=>{if(live&&fog)fog.update({cells,light},options);}).catch(()=>{});
    return()=>{live=false;};
  },[element,cells,light,options.gm,options.clouds]);
  useEffect(()=>()=>{const board=element.current?.fxHost?.()?.board;if(board)drop(board);},[element]);
}
