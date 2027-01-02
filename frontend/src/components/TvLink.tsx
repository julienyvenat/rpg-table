/** YVE-539 : rattacher une télé depuis la table du MJ, pas seulement depuis le salon du hub (P-5). Le MJ saisit le code
 * affiché par la télé (/tv) ; la liste montre les télés rattachées à la partie, chacune détachable. */
import {useCallback,useEffect,useState} from 'react';
import {api} from '../api';
import type {Table} from '../hooks/useTable';

type Pairing={id:string;paired_at:string|null;last_seen_at:string|null};

const ERRORS:Record<string,string>={
  tv_code_unknown:'Code inconnu ou expiré : vérifiez le code affiché sur la télé.',
  rate_limited:'Trop d’essais : patientez une minute avant de réessayer.',
  validation_error:'Saisissez le code à six caractères affiché sur la télé.',
};

/** YVE-554 : la pastille « Télé reliée » du haut de l'écran du MJ, relue quand une télé est rattachée ou détachée. */
export function useTvLinked(table:Table){
  const [linked,setLinked]=useState<boolean|null>(null);
  const load=useCallback(()=>api(table.base+'/tv-pairings').then(value=>setLinked(Array.isArray(value?.items)&&value.items.length>0)).catch(()=>{}),[table.base]);
  useEffect(()=>{void load();for(const name of ['table-resync','tv-pairings-changed'])window.addEventListener(name,load);
    return()=>{for(const name of ['table-resync','tv-pairings-changed'])window.removeEventListener(name,load);};},[load]);
  return linked;
}

export function TvLink({table}:{table:Table}){
  const {base,me}=table;
  const [items,setItems]=useState<Pairing[]|null>(null),[listError,setListError]=useState(false),[code,setCode]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  const load=useCallback(()=>api(base+'/tv-pairings').then(value=>{setItems(Array.isArray(value?.items)?value.items:[]);setListError(false);}).catch(()=>setListError(true)),[base]);
  useEffect(()=>{void load();window.addEventListener('table-resync',load);return()=>window.removeEventListener('table-resync',load);},[load]);
  const run=async(action:()=>Promise<unknown>)=>{setBusy(true);setError('');
    try{await action();await load();window.dispatchEvent(new Event('tv-pairings-changed'));return true;}
    catch(err){const reason=(err as Error).message;setError(ERRORS[reason]||'La télé n’a pas pu être rattachée. Réessayez.');return false;}
    finally{setBusy(false);}};
  const attach=async()=>{if(await run(()=>api(base+'/tv-pairings',{method:'POST',body:JSON.stringify({code:code.trim()})},me?.csrf_token)))setCode('');};
  const detach=(id:string)=>void run(()=>api(base+'/tv-pairings/'+id,{method:'DELETE'},me?.csrf_token));
  return <section className="panel tv-link"><h2>Télé</h2>
    <p className="muted small">Ouvrez <strong>/tv</strong> sur la télé, puis saisissez le code qu’elle affiche.</p>
    <form className="row" onSubmit={e=>{e.preventDefault();if(code.trim())void attach();}}>
      <label>Code affiché sur la télé<input value={code} maxLength={16} autoComplete="off" autoCapitalize="characters" onChange={e=>setCode(e.target.value)}/></label>
      <button className="secondary" disabled={busy||!code.trim()}>Rattacher la télé</button></form>
    {error&&<p role="alert">{error}</p>}
    {listError&&<p className="muted small" role="status">La liste des télés est indisponible pour le moment.</p>}
    {items===null?null:items.length?<ul className="list">{items.map((item,i)=><li key={item.id}><span>Télé {i+1} <small>{item.last_seen_at?'déjà connectée':'pas encore connectée'}</small></span>
      <button className="quiet small" disabled={busy} onClick={()=>detach(item.id)}>Détacher</button></li>)}</ul>
      :<p className="muted small">Aucune télé rattachée.</p>}
  </section>;
}
