/** Panneau « À venir » du MJ (accès rapide aux tables, lot 6, ART-16) : ce qui est préparé pour la scène en cours et ses
 * suites, à valider ou corriger avant son apparition. MJ seul : jamais affiché ni demandé côté joueur ou TV. */
import {useCallback,useEffect,useState} from 'react';
import {api} from '../api';
import type {Table} from '../hooks/useTable';

type Status='prepared'|'validated'|'corrected'|'appeared'|'unused';
type Item={id:string;scene_id:string;scene_title:string;distance:number;kind:string;key:string|null;npc_id:string|null;ready:boolean;improvised:boolean;media:number;status:Status;text:string;can_correct:boolean;proposed_by:string|null;note:string|null};
type History={id:string;scene_id:string|null;kind:string|null;status:'unused'};
type Listing={scene_id:string|null;items:Item[];history:History[];unavailable:boolean};

const WORDS={
  fr:{title:'À venir',private:'Privé MJ',intro:'Préparé pour la scène en cours et les suivantes. Sans validation, tout apparaît tel que préparé.',
    none:'Rien de préparé pour la suite.',unavailable:'Le codex est momentanément indisponible ; la partie continue.',validate:'Valider',correct:'Corriger',save:'Enregistrer la correction',cancel:'Annuler',
    text:'Texte corrigé',proposed:'Proposé par le MJ IA',notReady:'en préparation',unused:'Préparé et non utilisé (gardé pour une prochaine séance)',current:'scène en cours',
    status:{prepared:'préparé',validated:'validé',corrected:'corrigé',appeared:'apparu',unused:'non utilisé'} as Record<Status,string>,
    kind:{narration:'Narration',npc_line:'Réplique',image:'Image',music:'Musique'} as Record<string,string>},
  en:{title:'Coming up',private:'GM only',intro:'Prepared for the current scene and the next ones. Without validation, everything appears as prepared.',
    none:'Nothing prepared ahead.',unavailable:'The codex is temporarily unavailable; the game goes on.',validate:'Validate',correct:'Correct',save:'Save the correction',cancel:'Cancel',
    text:'Corrected text',proposed:'Proposed by the AI GM',notReady:'being prepared',unused:'Prepared and unused (kept for a later session)',current:'current scene',
    status:{prepared:'prepared',validated:'validated',corrected:'corrected',appeared:'appeared',unused:'unused'} as Record<Status,string>,
    kind:{narration:'Narration',npc_line:'Line',image:'Image',music:'Music'} as Record<string,string>}};

export function Upcoming({table,readonly=false}:{table:Table;readonly?:boolean}){
  const words=WORDS[table.lang],[listing,setListing]=useState<Listing|null>(null),[failed,setFailed]=useState(false),[editing,setEditing]=useState(''),[text,setText]=useState('');
  const load=useCallback(()=>api(`${table.base}/scenes/upcoming?lang=${table.lang}`).then(value=>{if(!Array.isArray(value?.items))throw new Error('invalid');setListing(value);setFailed(false);}).catch(()=>setFailed(true)),[table.base,table.lang]);
  useEffect(()=>{if(table.ready)load();},[table.ready,load]);
  const last=table.game.events.at(-1);
  // Le serveur prévient le MJ seul (`upcoming.changed`) ; une scène lancée ou un élément joué change aussi les statuts.
  useEffect(()=>{if(last&&['upcoming.changed','scene.stage','narration.published'].includes(last.type))load();},[last,load]);
  const act=async(action:'validate'|'correct',body:Record<string,unknown>)=>{if(await table.mutate(`/scenes/upcoming/${action}`,body)){setEditing('');load();}};
  if(failed&&!listing)return null;
  const items=listing?.items||[];
  return <section className="panel upcoming" aria-label={words.title}><div className="section-title"><h2>{words.title}</h2><span>{words.private}</span></div>
    <p className="muted small">{words.intro}</p>
    {listing?.unavailable&&<p className="muted small" role="status">{words.unavailable}</p>}
    {listing&&!listing.unavailable&&!items.length&&<p className="muted small">{words.none}</p>}
    <ul className="list upcoming-items">{items.map(item=><li key={item.id} className={`upcoming-${item.status}`} data-status={item.status}>
      <span><small>{words.kind[item.kind]||item.kind}{item.npc_id?' · '+item.npc_id.replace('npc/',''):''} · {item.distance===0?words.current:item.scene_title}{item.ready?'':' · '+words.notReady}</small>
        <strong className="upcoming-status"> {words.status[item.status]}</strong>
        {item.proposed_by&&<small className="upcoming-proposed"> · {words.proposed}{item.note?' : '+item.note:''}</small>}
        {item.text&&<><br/>{item.text}</>}</span>
      {!readonly&&item.status!=='appeared'&&item.status!=='unused'&&<span className="upcoming-actions">
        {item.status==='prepared'&&<button className="secondary small" disabled={table.busy} onClick={()=>act('validate',{element_id:item.id})}>{words.validate}</button>}
        {item.can_correct&&<button className="secondary small" disabled={table.busy} onClick={()=>{setEditing(item.id);setText(item.text);}}>{words.correct}</button>}</span>}
      {editing===item.id&&<form className="upcoming-correct" onSubmit={e=>{e.preventDefault();act('correct',{element_id:item.id,text,lang:table.lang});}}>
        <label>{words.text}<textarea rows={3} maxLength={4000} required value={text} onChange={e=>setText(e.target.value)}/></label>
        <button disabled={table.busy||!text.trim()}>{words.save}</button> <button type="button" className="secondary" onClick={()=>setEditing('')}>{words.cancel}</button></form>}
    </li>)}</ul>
    {Boolean(listing?.history.length)&&<details><summary>{words.status.unused} ({listing!.history.length})</summary><p className="muted small">{words.unused}</p>
      <ul className="list">{listing!.history.map(entry=><li key={entry.id}><small>{words.kind[entry.kind||'']||entry.kind} · {entry.id.replace('prepared/','')}</small></li>)}</ul></details>}
  </section>;
}
