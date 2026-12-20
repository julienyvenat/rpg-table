/** Carte d'exploration (CDC Direction artistique, lot 2) : fil d'Ariane monde › région › lieu et réglage du MJ. */
import {useEffect,useState} from 'react';
import type {Snapshot} from '../types';

type MapKind='world'|'region'|'place';
const KINDS:[MapKind|'',string][]=[['','Non précisé'],['world','Monde (vue aérienne)'],['region','Région (grille hexagonale)'],['place','Lieu (vue de dessus)']];
const LEVELS=['Monde','Région','Lieu'];

/** EX-DA-4 : où se trouve le groupe ; rien tant que le MJ ne l'a pas indiqué. */
export function Breadcrumb({map}:{map:Snapshot['map']}){
  const path=map.path||[];
  if(!path.length)return null;
  return <nav className="breadcrumb" aria-label="Fil d'Ariane"><ol>{path.map((name,i)=><li key={i} aria-current={i===path.length-1?'location':undefined}>{name}</li>)}</ol></nav>;
}

/** Niveau de la carte et fil d'Ariane, envoyés avec la carte entière (map.update). */
export function MapLevel({snapshot,send}:{snapshot:Snapshot;send:(type:string,payload:Record<string,unknown>)=>boolean}){
  const map=snapshot.map;
  const [kind,setKind]=useState<MapKind|''>(map.kind||'');
  const [path,setPath]=useState<string[]>(LEVELS.map((_,i)=>map.path?.[i]||''));
  useEffect(()=>{setKind(map.kind||'');setPath(LEVELS.map((_,i)=>map.path?.[i]||''));},[map.kind,(map.path||[]).join('\u0000')]);
  const apply=()=>{
    const {kind:_k,path:_p,...rest}=map;
    const names=path.map(p=>p.trim()).filter(Boolean);
    send('map.update',{map:{...rest,...(kind?{kind}:{}),...(names.length?{path:names}:{})}});
  };
  // Carte du monde (CDC Carte du monde, lot 1) : la même vue pour toute la table, le plateau revient d'un clic.
  const toggleWorld=()=>{
    const {kind:_k,path:_p,world_map:_w,...rest}=map;
    send('map.update',{map:map.world_map?{...rest,...(kind?{kind}:{}),...(map.path?.length?{path:map.path}:{})}:{...rest,world_map:'world',kind:'world',path:map.path?.length?map.path:undefined}});
  };
  return <section className="panel map-level"><h2>Carte d’exploration</h2>
    <label>Type de carte<select value={kind} onChange={e=>setKind(e.target.value as MapKind|'')}>{KINDS.map(([value,text])=><option key={value} value={value}>{text}</option>)}</select></label>
    <div className="fields three">{LEVELS.map((level,i)=><label key={level}>{level}<input value={path[i]} maxLength={80} onChange={e=>setPath(path.map((p,j)=>j===i?e.target.value:p))}/></label>)}</div>
    <div className="controls"><button className="secondary" onClick={apply}>Appliquer</button>
      <button className="secondary" aria-pressed={Boolean(map.world_map)} onClick={toggleWorld}>{map.world_map?'Revenir au plateau':'Montrer la carte du monde'}</button></div>
    <p className="muted small">Le fil d’Ariane et le type de carte sont visibles des joueurs et de la TV. La carte du monde remplace le plateau d’exploration sur tous les écrans ; sans carte dans l’univers, elle montre la liste des lieux connus.</p>
  </section>;
}
