/** « Précédemment dans la campagne… » (mémoire de campagne, lot 2) : résumé joueurs court et sans secret, rédigé par
 * rpg-gm-agents. Relisible pendant la séance (MC-11) ; le MJ IA le fait lire d'office sur la télé, le MJ humain choisit
 * de le faire lire (MC-10). La télé le dit avec la voix du MJ comme toute narration publique. */
import {useEffect,useState} from 'react';
import type {ReactNode} from 'react';
import {api} from '../api';
import type {Table} from '../hooks/useTable';
import type {Event} from '../types';

type Recap={text:string;event_id:string|null};

export function RecapPanel({table,events,canRead=false,open,empty=null}:{table:Table;events:Event[];canRead?:boolean;open?:boolean;empty?:ReactNode}){
  const [recap,setRecap]=useState<Recap|null>(null);
  const read=events.find(event=>event.type==='recap.published');
  useEffect(()=>{let live=true;api(table.base+'/recap').then(value=>{if(live)setRecap(value);}).catch(()=>{});return()=>{live=false;};},[table.base,read?.event_id]);
  const text=(typeof read?.payload?.text==='string'?read.payload.text:'')||recap?.text;
  if(!text)return <>{empty}</>;
  const done=Boolean(read||recap?.event_id);
  return <details className="panel recap" open={open??(canRead&&!done)}><summary>Précédemment dans la campagne…</summary><p>{text}</p>
    {canRead&&!done&&<button className="secondary" disabled={table.busy} onClick={async()=>{const value=await table.mutate('/recap/read',{});if(value)setRecap(value);}}>Lire aux joueurs sur la télé</button>}
  </details>;
}
