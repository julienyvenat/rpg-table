/** Mesure des distances (CDC Mesure des distances, lot 1): the « Mesurer » tool, a ruler with waypoints, private by
 *  default and shared on the TV in one gesture. The map draws the ruler under the finger; the table asks the rules
 *  engine when the finger stops. */
import {useCallback,useEffect,useRef,useState} from 'react';
import {api} from '../api';
import {op} from '../modes';
import type {Table} from '../hooks/useTable';

type Point={x:number;y:number};
export type MeasureResult={measure_id:string;points:Point[];shared:boolean;distance:{cells:number;feet:number;meters:number};approximate:boolean;diagonal_method:string|null;notes:string[];altitudes_m?:number[]};
export type Ruler={measure_id:string;result:MeasureResult|null};

const TEXT={
  fr:{tool:'📏 Mesurer',close:'Fermer la règle',hint:'Glissez le doigt d’un point à un autre ; chaque nouvel appui ajoute un point de passage.',
    pending:'Mesure en cours…',share:'Partager sur la télé',unshare:'Ne plus partager',clear:'Effacer',approximate:'Distance approximative : le moteur de règles ne répond pas.',flat:'Distance approximative, calculée à plat par la table.',height:'Hauteur comprise :',
    private:'Visible par vous seul.',shared:'Visible sur la télé et les écrans du groupe.',failed:'La mesure n’a pas pu être envoyée à la table.',sight:'On ne mesure que ce que vos personnages connaissent.'},
  en:{tool:'📏 Measure',close:'Close the ruler',hint:'Slide your finger from one point to another; each new touch adds a waypoint.',
    pending:'Measuring…',share:'Share on the TV',unshare:'Stop sharing',clear:'Clear',approximate:'Approximate distance: the rules engine is not answering.',flat:'Approximate distance, measured flat by the table.',height:'Height included:',
    private:'Only you can see it.',shared:'Shown on the TV and the group’s screens.',failed:'The measure could not reach the table.',sight:'You can only measure what your characters know.'},
};

/** « 9 m (6 cases) »: metres and cells (MD-1), the same label as on the map. */
export function distanceText(result:Pick<MeasureResult,'distance'|'approximate'>,lang:'en'|'fr'){
  const {cells,meters}=result.distance;
  const unit=lang==='en'?(cells===1?'square':'squares'):(cells===1?'case':'cases');
  return `${result.approximate?'≈ ':''}${(Math.round(meters*10)/10).toLocaleString(lang)} m (${cells} ${unit})`;
}

/** Rulers shared by the room (MD-9): read again at each (re)connection, then followed through the WebSocket. */
export function useSharedMeasures(table:Table,tv=false){
  const feed=table.game.measures;
  useEffect(()=>{
    if(!table.game.connected)return;
    const known=new Set(feed.items.keys());
    api(table.base+'/measures'+(tv?'?view=tv':'')).then(value=>feed.replace((Array.isArray(value?.items)?value.items:[]).filter((m:MeasureResult)=>m.shared),known)).catch(()=>{});
  },[table.game.connected,table.base,feed,tv]);
}

/** The « Mesurer » tool of one screen: its ruler for the map, its handler for the map's events, and its toolbar. */
export function useMeasureTool(table:Table){
  const [ruler,setRuler]=useState<Ruler|null>(null),[pending,setPending]=useState(false),[failed,setFailed]=useState<false|'failed'|'sight'>(false);
  // `drafts` counts the finger's moves: an answer asked before the last move is already stale.
  const asked=useRef(''),current=useRef<Ruler|null>(null),drafts=useRef(0),since=useRef(0),gone=useRef(false);
  current.current=ruler;
  const lang=table.lang==='en'?'en':'fr',text=TEXT[lang];
  // A ruler never outlives its tool: closing it (or leaving the screen) takes it off the TV as well.
  const forget=useCallback((id:string|undefined)=>{if(id&&table.me)api(`${table.base}/measures/${id}`,{method:'DELETE'},table.me.csrf_token).catch(()=>{});},[table.base,table.me]);
  const send=useCallback(async(points:Point[],shared:boolean)=>{
    const id=current.current?.measure_id;
    if(!id||!table.me)return;
    const key=JSON.stringify([id,points,shared]);
    if(key===asked.current){
      // Back on the points already asked for: their answer is shown, or the one still on its way is valid again.
      if(JSON.stringify(current.current?.result?.points)===JSON.stringify(points))setPending(false);else since.current=drafts.current;
      return;
    }
    asked.current=key;setPending(true);setFailed(false);
    since.current=drafts.current;
    try{
      const value:MeasureResult=await api(table.base+'/measures',{method:'POST',body:JSON.stringify({measure_id:id,points,shared,lang})},table.me.csrf_token);
      // An answer for a ruler already closed has put it back at the table (and maybe on the TV): take it away again.
      if(gone.current||current.current?.measure_id!==id){forget(id);return;}
      if(asked.current!==key)return;
      if(drafts.current!==since.current){asked.current='';return;}  // the finger moved on: keep « Mesure en cours… » until it stops
      setRuler({measure_id:id,result:value});setPending(false);
    }catch(error){if(asked.current===key){asked.current='';setFailed((error as Error)?.message==='measure_out_of_sight'?'sight':'failed');setPending(false);}}
  },[table.base,table.me,lang,forget]);
  const onMeasure=useCallback((value:{measure_id:string;points:Point[];stop:boolean})=>{
    if(value.measure_id!==current.current?.measure_id)return;
    if(!value.stop){drafts.current+=1;setPending(true);return;}
    void send(value.points,Boolean(current.current?.result?.shared));
  },[send]);
  const leave=useRef(forget);
  leave.current=forget;
  useEffect(()=>()=>{gone.current=true;leave.current(current.current?.result?current.current.measure_id:undefined);},[]);
  // The GM took this ruler off the TV (MD-11): it is private again, and the next stop of the finger keeps it so.
  const feed=table.game.measures;
  useEffect(()=>feed.subscribe(change=>{
    const mine=current.current;
    if(change.kind!=='cleared'||change.id!==mine?.measure_id||!mine.result?.shared)return;
    setRuler({measure_id:mine.measure_id,result:{...mine.result,shared:false}});
  }),[feed]);
  const restart=()=>{forget(ruler?.result?ruler.measure_id:undefined);asked.current='';setPending(false);setFailed(false);setRuler({measure_id:op(),result:null});};
  const close=()=>{forget(ruler?.result?ruler.measure_id:undefined);asked.current='';setPending(false);setFailed(false);setRuler(null);};
  const result=ruler?.result;
  const toolbar=!ruler
    ?<button type="button" className="secondary small measure-open" onClick={restart}>{text.tool}</button>
    :<div className="measure-bar" role="group" aria-label={text.tool}>
      <p className="measure-value" role="status" aria-live="polite">{pending?text.pending:result?distanceText(result,lang):text.hint}</p>
      {result?.approximate&&!pending&&<p className="muted small">{result.notes?.includes('rules_unavailable')?text.approximate:text.flat}</p>}
      {result?.altitudes_m&&!result.approximate&&!pending&&<p className="muted small measure-height">{text.height} {result.altitudes_m.map(a=>`${a.toLocaleString(lang)} m`).join(' → ')}</p>}
      {failed&&<p className="muted small" role="alert">{text[failed]}</p>}
      {result&&!pending&&<p className="muted small">{result.shared?text.shared:text.private}</p>}
      <div className="controls">
        <button type="button" className="small" aria-pressed={Boolean(result?.shared)} disabled={!result||pending} onClick={()=>result&&send(result.points,!result.shared)}>{result?.shared?text.unshare:text.share}</button>
        <button type="button" className="secondary small" disabled={!result&&!pending} onClick={restart}>{text.clear}</button>
        <button type="button" className="quiet small" onClick={close}>{text.close}</button>
      </div>
    </div>;
  return {ruler,onMeasure,toolbar};
}
