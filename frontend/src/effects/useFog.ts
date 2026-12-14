/** Draws the party's discoveries on a battlemap or an exploration map (CDC Murs, portes, vision et éclairage, lot 7;
 * CDC Direction artistique, lot 4): clouds, grey explored areas, shadows, the hexagons and the line of sight.
 * Presentation only: the cells and the light are already what this screen may see. */
import {useEffect,useRef} from 'react';
import type {MutableRefObject} from 'react';
import type {MapElement} from '../components/BattleMap';
import {loadEffects} from './useCombatFx';
import type {Fog,FogOptions,FogView} from './fog';

const fogs=new Map<HTMLElement,{key:string;fog:Promise<Fog>}>();
function drop(board:HTMLElement){
  const item=fogs.get(board);fogs.delete(board);
  // The lot 1 mask (SVG) comes back when there are no clouds over the map.
  (board.getRootNode() as ShadowRoot).host?.removeAttribute('clouds');
  item?.fog.then(fog=>fog.destroy()).catch(()=>{});
}

/** The board's fog layer, made again when the grid changes size; a closed map gives its WebGL context back. */
async function fogFor(map:MapElement,options:FogOptions){
  for(const board of [...fogs.keys()])if(!board.isConnected)drop(board);
  const host=map.fxHost?.();
  if(!host)return null;
  const key=`${host.columns}x${host.rows}x${host.cell}`,known=fogs.get(host.board);
  if(known?.key===key)return known.fog;
  if(known)drop(host.board);
  const fog=loadEffects().then(effects=>effects.createFog(host,options)).then(made=>{
    // A lost WebGL context leaves a blank layer: back to the lot 1 masks until the map is drawn again.
    made.app.canvas.addEventListener('webglcontextlost',()=>{if(fogs.get(host.board)?.fog===fog)drop(host.board);});
    return made;
  });
  fogs.set(host.board,{key,fog});
  fog.catch(()=>{if(fogs.get(host.board)?.fog===fog)fogs.delete(host.board);});
  return fog;
}

/** `size`: the grid (columns, rows, cell size); the layer is made again when it changes. */
export function useFog(element:MutableRefObject<MapElement|null>,view:FogView|null,options:FogOptions,size:string){
  const {cells,light,sight,region}=view||{cells:null,light:null,sight:false,region:false};
  // The board this hook draws on, kept here: at unmount React has already emptied `element`.
  const board=useRef<HTMLElement|null>(null);
  useEffect(()=>{
    const map=element.current;
    if(!map)return;
    board.current=map.fxHost?.()?.board||board.current;
    // A map without walls: everything is visible, nothing to draw.
    if(!cells){if(board.current)drop(board.current);return;}
    let live=true;
    // Drawing in error never touches the game: the map stays as it is (the server already hid what must be).
    // Once the clouds are drawn they replace the black mask of the lot 1 fog (`clouds` on the map hides it).
    fogFor(map,options).then(fog=>{if(live&&fog){fog.update({cells,light,sight,region},options);map.setAttribute('clouds','');}}).catch(()=>{});
    return()=>{live=false;};
  },[element,cells,light,sight,region,options.gm,options.clouds,size]);
  // A closed map gives its WebGL context back at once, even if the layer is still being made (`drop` waits for it).
  useEffect(()=>()=>{if(board.current)drop(board.current);},[]);
}
