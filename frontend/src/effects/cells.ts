/** What the party has discovered, one character per cell (0 unexplored, 1 explored out of sight, 2 visible), for the
 * clouds (CDC Direction artistique, lot 4). A map with walls: the server's `vision.cells`, the GM's fog already in.
 * Without walls: the lot 1 fog, its revealed and always-hidden rectangles. These shapes are no secret; what lies under
 * them never reached this screen. `null`: no fog at all, nothing to draw. */
import type {Rect,Snapshot} from '../types';

export function partyCells(snapshot:Snapshot|null|undefined):string|null{
  if(!snapshot)return null;
  const vision=snapshot.vision as {cells?:string}|undefined;
  if(vision?.cells)return vision.cells;
  const fog=snapshot.fog as Snapshot['fog']|Rect[]|undefined;
  const hidden=Array.isArray(fog)?fog:fog?.hidden||[],enabled=!Array.isArray(fog)&&Boolean(fog?.enabled);
  if(!enabled&&!hidden.length)return null;
  const {width,height}=snapshot.map,cells=new Array<string>(width*height).fill(enabled?'0':'2');
  const paint=(rect:Rect,value:string)=>{
    for(let y=Math.max(0,rect.y);y<Math.min(height,rect.y+rect.h);y++)
      for(let x=Math.max(0,rect.x);x<Math.min(width,rect.x+rect.w);x++)cells[y*width+x]=value;
  };
  if(enabled)for(const rect of (fog as Snapshot['fog']).revealed||[])paint(rect,'2');
  for(const rect of hidden)paint(rect,'0');
  return cells.join('');
}
