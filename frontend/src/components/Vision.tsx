/** Murs, portes, vision et éclairage, lots 4 et 5 : portes d'un clic, porte verrouillée (jet du moteur, difficulté
 *  cachée), lumière portée du joueur ; panneau du MJ (ambiance, lumières, portes). Le serveur décide de tout. */
import {useCallback,useEffect,useState} from 'react';
import {api} from '../api';
import {op} from '../modes';
import type {Table} from '../hooks/useTable';
import {metres,shown} from './TurnEconomy';
import type {AmbianceSetting,Token} from '../types';

const AMBIANCES:[AmbianceSetting|'',string][]=[['clock','Suivre l’horloge'],['day','Jour'],['dusk','Crépuscule'],['night','Nuit'],['underground','Souterrain'],['','Éclairage désactivé (tout est éclairé)']];
const DOORS:Record<string,string>={open:'Ouverte',closed:'Fermée',locked:'Verrouillée'};

function failure(error:unknown){return (error as {message?:string})?.message||'request_failed';}

/** MV-20, MV-21: a click on a door the character knows of; a locked door asks how to open it. */
export function useDoors(table:Table,token:Token|undefined){
  const [locked,setLocked]=useState<string|null>(null),[message,setMessage]=useState('');
  const use=useCallback(async(wall:string,method?:'pick'|'force')=>{
    const snapshot=table.game.snapshot;
    if(!token||!snapshot){setMessage('Aucun personnage à vous sur la carte.');return;}
    try{
      const result=await api(table.base+'/doors/use',{method:'POST',body:JSON.stringify({operation_id:op(),expected_version:snapshot.version,wall_id:wall,token_id:token.id,...(method?{method}:{})})},table.me!.csrf_token);
      // Still locked: the player may try the other way (pick, then force).
      setLocked(result.door==='locked'?wall:null);
      if(result.door==='locked'){
        const roll=result.roll?` (dé ${result.roll.dice.join(', ')}${result.roll.total!=null?`, total ${result.roll.total}`:''})`:'';
        setMessage(result.success===false?`Échec${roll} : la porte reste verrouillée.`:'Le MJ tranche : la porte reste verrouillée pour l’instant.');
      }else setMessage(result.door==='open'?(method?'La serrure cède : la porte s’ouvre.':'Porte ouverte.'):'Porte fermée.');
    }catch(error){
      const code=failure(error);
      if(code==='door_locked'){setLocked(wall);setMessage('');}
      else setMessage(code==='door_not_adjacent'?'Approchez votre personnage de la porte.':'La porte ne répond pas, réessayez.');
    }
  },[table,token]);
  return {use,locked,message,cancel:()=>setLocked(null),clear:()=>setMessage('')};
}

export function DoorDialog({doors}:{doors:ReturnType<typeof useDoors>}){
  return <>
    {doors.locked&&<div className="door-dialog" role="dialog" aria-label="Porte verrouillée">
      <p>La porte est verrouillée.</p>
      <div className="controls"><button onClick={()=>doors.use(doors.locked!,'pick')}>Crocheter</button>
        <button onClick={()=>doors.use(doors.locked!,'force')}>Forcer</button>
        <button className="quiet" onClick={doors.cancel}>Laisser</button></div>
    </div>}
    {doors.message&&<p className="door-message" role="status">{doors.message}</p>}
  </>;
}

/** MV-16: the player switches the light their character carries. */
export function MyLight({table,token}:{table:Table;token:Token|undefined}){
  const [error,setError]=useState('');
  if(!token?.light)return null;
  const on=token.light.on;
  const toggle=()=>api(table.base+'/lights/toggle',{method:'POST',body:JSON.stringify({operation_id:op(),expected_version:table.game.snapshot!.version,token_id:token.id,on:!on})},table.me!.csrf_token)
    .then(()=>setError('')).catch(()=>setError('La lumière ne répond pas, réessayez.'));
  return <div className="my-light"><button className="secondary" aria-pressed={on} onClick={toggle}>{on?'Éteindre ma lumière':'Allumer ma lumière'}</button>{error&&<span className="muted small">{error}</span>}</div>;
}

type Wall={id:string;kind:string;door?:'open'|'closed'|'locked';secret?:boolean;discovered?:boolean;dc?:number|null};
type Light={id:string;bright:number;dim:number;on:boolean};

/** MJ (MV-16, MV-17, MV-19, MV-22): ambiance of the map, its lights and doors. Read from GET /walls, GM only. */
export function VisionControls({table,readonly=false}:{table:Table;readonly?:boolean}){
  const snapshot=table.game.snapshot!;
  const gm=snapshot.vision&&'status' in snapshot.vision?snapshot.vision:null;
  const [walls,setWalls]=useState<{walls:Wall[];lights:Light[];ambiance:AmbianceSetting|null}|null>(null),[error,setError]=useState('');
  useEffect(()=>{if(gm)api(table.base+'/walls').then(value=>setWalls(Array.isArray(value?.walls)&&Array.isArray(value?.lights)?value:null)).catch(()=>setWalls(null));},[table.base,snapshot.version,Boolean(gm)]);
  if(!gm||!walls)return null;
  const post=(path:string,body:Record<string,unknown>)=>api(table.base+path,{method:'POST',body:JSON.stringify({operation_id:op(),expected_version:table.game.snapshot!.version,...body})},table.me!.csrf_token)
    .then(()=>setError('')).catch(()=>setError('Changement refusé : la table a peut-être bougé, réessayez.'));
  const doors=walls.walls.filter(w=>w.kind==='door');
  return <section className="panel vision-controls"><h2>Éclairage et portes</h2>
    <label>Ambiance<select value={walls.ambiance??''} disabled={readonly} onChange={e=>post('/ambiance',{ambiance:e.target.value||null})}>
      {AMBIANCES.map(([value,text])=><option key={value} value={value}>{text}</option>)}</select></label>
    {gm.ambiance&&<p className="muted small">En ce moment : {AMBIANCES.find(([v])=>v===gm.ambiance)?.[1]}</p>}
    {walls.lights.length>0&&<fieldset><legend>Lumières de la carte</legend>{walls.lights.map(light=><label key={light.id} className="check">
      <input type="checkbox" checked={light.on} disabled={readonly} onChange={e=>post('/lights/toggle',{light_id:light.id,on:e.target.checked})}/>{light.id} ({table.lang==='en'?`${light.bright} / ${light.dim} ft`:`${shown(metres(light.bright))} / ${shown(metres(light.dim))}`})</label>)}</fieldset>}
    {doors.length>0&&<fieldset><legend>Portes</legend>{doors.map(door=><div key={door.id} className="door-row">
      <span>{door.id}{door.secret?(door.discovered?' · secrète, découverte':' · secrète'):''}{door.dc!=null?` · DD ${door.dc}`:''}</span>
      <select aria-label={`État de la porte ${door.id}`} value={door.door||'closed'} disabled={readonly} onChange={e=>post('/doors',{wall_id:door.id,door:e.target.value})}>
        {Object.entries(DOORS).map(([value,text])=><option key={value} value={value}>{text}</option>)}</select>
      {door.secret&&!door.discovered&&!readonly&&<button className="quiet" onClick={()=>post('/doors',{wall_id:door.id,discovered:true})}>Révéler</button>}
    </div>)}</fieldset>}
    {error&&<p className="error" role="alert">{error}</p>}
  </section>;
}
