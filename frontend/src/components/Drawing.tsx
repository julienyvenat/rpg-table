/** Dessin et pointeur partagé (CDC Dessin et pointeur partagé, lot 0): the « Dessiner » tool of a screen. Point (a
 *  touch, or a long touch without any tool, DP-1, DP-5), draw by hand, a line, an arrow or a circle in one's own colour
 *  (DP-2, DP-3), seen by the whole group and the TV (DP-6); drawings fade after 8 s unless pinned (DP-4). Lot 1: the GM
 *  shows a private drawing to the group (DP-7), clears every drawing, and switches drawing off for players (DP-9). */
import {useCallback,useEffect,useMemo,useState} from 'react';
import type {DrawGesture,DrawTool} from './BattleMap';
import type {Table} from '../hooks/useTable';

type Tool=DrawTool['tool'];
const TOOLS:Tool[]=['pointer','freehand','line','arrow','circle'];
const TEXT={
  fr:{open:'✏️ Dessiner',close:'Fermer',label:'Dessin et pointeur',colour:'Votre couleur',pin:'📌 Épingler le dernier dessin',unpin:'Retirer mon dernier dessin épinglé',
    private:'Dessin privé (vous seul)',show:'👁️ Montrer au groupe',clear:'🧽 Tout effacer',players:'Les joueurs peuvent dessiner et pointer (séance)',off:'Le MJ a coupé le dessin pour les joueurs.',hint:{pointer:'Touchez la carte : un signal apparaît chez tout le monde.',draw:'Tracez du doigt : le dessin s’efface après 8 s, sauf s’il est épinglé.'},
    tools:{pointer:'👆 Pointer',freehand:'〰️ Main levée',line:'➖ Ligne',arrow:'➡️ Flèche',circle:'⭕ Cercle'},
    errors:{drawing_disabled:'Le MJ a coupé le dessin pour les joueurs.',hidden_area:'Cette zone est cachée : on ne peut pas y pointer ni y dessiner.',drawing_not_found:'Ce dessin a déjà disparu.',drawings_full:'Trop de dessins épinglés : retirez-en un.'} as Record<string,string>},
  en:{open:'✏️ Draw',close:'Close',label:'Drawing and pointer',colour:'Your colour',pin:'📌 Pin the last drawing',unpin:'Remove my last pinned drawing',
    private:'Private drawing (only you)',show:'👁️ Show the group',clear:'🧽 Clear all',players:'Players may draw and point (session)',off:'The GM switched drawing off for players.',hint:{pointer:'Touch the map: a signal appears on every screen.',draw:'Draw with your finger: it fades after 8 s unless pinned.'},
    tools:{pointer:'👆 Point',freehand:'〰️ Freehand',line:'➖ Line',arrow:'➡️ Arrow',circle:'⭕ Circle'},
    errors:{drawing_disabled:'The GM switched drawing off for players.',hidden_area:'That area is hidden: you cannot point or draw there.',drawing_not_found:'That drawing is already gone.',drawings_full:'Too many pinned drawings: remove one.'} as Record<string,string>},
};

/** The tool of one screen: its tool for the map, its handler for the map's gestures, and its toolbar. `gm`: the GM may
 *  keep a drawing for themselves (DP-7). */
export function useDrawingTool(table:Table,gm=false){
  const [tool,setTool]=useState<Tool|null>(null),[open,setOpen]=useState(false),[secret,setSecret]=useState(false);
  const feed=table.game.drawings,lang=table.lang==='en'?'en':'fr',text=TEXT[lang],me=table.me?.subject;
  // The toolbar follows what is on the screens (the last drawing to pin, the pinned ones to remove).
  const [,setTick]=useState(0);
  useEffect(()=>feed.subscribe(()=>setTick(t=>t+1)),[feed]);
  const visibility=gm&&secret?'private':'shared';
  const {transient,send,snapshot}=table.game;
  // DP-9: drawing switched off for players greys their tool out; the GM keeps drawing.
  const off=!gm&&snapshot?.player_drawing===false;
  useEffect(()=>{if(off){setOpen(false);setTool(null);}},[off]);
  const onDraw=useCallback((gesture:DrawGesture)=>{
    if(gesture.kind==='pointer')transient('pointer.show',gesture.detail);
    else if(gesture.kind==='stroke')transient('drawing.stroke',gesture.detail);
    else send('drawing.create',gesture.detail);
  },[transient,send]);
  const shown=feed.shown();
  const last=shown.find(d=>!d.pinned);
  const mine=shown.find(d=>d.pinned&&(d.author_sub===me||gm));
  const secretOne=gm?shown.find(d=>d.visibility==='private'&&d.author_sub===me):undefined;
  const playersOn=snapshot?.player_drawing!==false;
  // The same object while the tool stays: the map drops the gesture under the finger when its tool changes (YVE-545).
  const drawTool=useMemo(()=>tool?{tool,visibility} as DrawTool:null,[tool,visibility]);
  const error=text.errors[table.game.error];
  const close=()=>{setOpen(false);setTool(null);};
  const toolbar=off
    ?<p className="muted small draw-off"><button type="button" className="secondary small draw-open" disabled>{text.open}</button>{text.off}</p>
    :!open
    ?<button type="button" className="secondary small draw-open" onClick={()=>{setOpen(true);setTool('pointer');}}>{text.open}</button>
    :<div className="draw-bar" role="group" aria-label={text.label}>
      <div className="controls draw-tools">
        {TOOLS.map(t=><button key={t} type="button" className="small" data-tool={t} aria-pressed={tool===t} onClick={()=>setTool(t)}>{text.tools[t]}</button>)}
      </div>
      <p className="muted small">{feed.color&&<span className="draw-swatch" style={{background:feed.color}} title={text.colour} aria-label={text.colour}/>}{tool==='pointer'?text.hint.pointer:text.hint.draw}</p>
      {error&&<p className="muted small" role="alert">{error}</p>}
      {gm&&<label className="check"><input type="checkbox" checked={secret} onChange={e=>setSecret(e.target.checked)}/>{text.private}</label>}
      {gm&&<label className="check"><input type="checkbox" checked={playersOn} disabled={table.busy||!snapshot}
        onChange={e=>snapshot&&table.mutate('/player-drawing',{expected_version:snapshot.version,enabled:e.target.checked},'PATCH')}/>{text.players}</label>}
      <div className="controls">
        <button type="button" className="small" disabled={!last} onClick={()=>last&&send('drawing.pin',{drawing_id:last.drawing_id})}>{text.pin}</button>
        {mine&&<button type="button" className="secondary small" onClick={()=>send('drawing.delete',{drawing_id:mine.drawing_id})}>{text.unpin}</button>}
        {gm&&<button type="button" className="small" disabled={!secretOne} onClick={()=>secretOne&&send('drawing.show',{drawing_id:secretOne.drawing_id})}>{text.show}</button>}
        {gm&&<button type="button" className="secondary small" onClick={()=>send('drawing.clear',{})}>{text.clear}</button>}
        <button type="button" className="quiet small" onClick={close}>{text.close}</button>
      </div>
    </div>;
  return {drawTool:off?null:drawTool,onDraw:off?undefined:onDraw,toolbar};
}
