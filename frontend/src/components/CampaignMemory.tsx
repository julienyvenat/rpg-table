/** Mémoire de campagne, vue du MJ (MC-5, MC-6) : consultation, ajout et correction sans interrompre la partie.
 *  Réservée à l'hôte : le serveur relaie le hub et refuse ces routes aux joueurs, à la TV et au MJ IA. Jamais diffusée en direct. */
import {useCallback,useEffect,useRef,useState} from 'react';
import {api} from '../api';
import type {Table} from '../hooks/useTable';

type Kind='fact'|'npc'|'promise'|'lead'|'place_visited'|'place_missed'|'summary';
type Attitude='hostile'|'indifferent'|'friendly';
export type MemoryEntry={id:string;kind:Kind;title:string;text:string;attitude:Attitude|null;status:'open'|'closed';session_ref:string|null;scene_ref:string|null;
  source:'ai'|'gm';gm_corrected:boolean;removed:boolean;lang:'en'|'fr';version:number;updated_at:string};
type Draft={id:string|null;version:number;kind:Kind;title:string;text:string;attitude:Attitude|''};

const KINDS:Kind[]=['fact','npc','promise','lead','place_visited','place_missed','summary'];
export const LABELS={
  fr:{title:'Mémoire de campagne',private:'Privé MJ',all:'Tout',search:'Rechercher',open:'Ouvert',closed:'Clos',any:'Ouverts et clos',corrected:'Corrigés par le MJ',removed:'Retirés',
    add:'Ajouter une entrée',edit:'Modifier',close:'Clore',reopen:'Rouvrir',remove:'Retirer',restore:'Restaurer',save:'Enregistrer',cancel:'Annuler',field_title:'Titre',field_text:'Détail',
    field_kind:'Type',field_attitude:'Attitude',none:'—',empty:'Aucune entrée pour ce filtre.',more:'Voir plus',retry:'Réessayer',loading:'Chargement…',badge:'corrigé par le MJ',
    origin:'Séance',scene:'Scène',by_ai:'Observé par le MJ IA',by_gm:'Ajouté par le MJ',gone:'retiré',total:'entrées',
    unavailable:'La mémoire de campagne est momentanément indisponible. La partie continue.',
    conflict:'Cette entrée a changé entre-temps : la version à jour est affichée. Votre saisie est conservée, vérifiez-la puis enregistrez de nouveau.',
    invalid:'Entrée refusée : vérifiez le titre et le détail.',missing:'Cette entrée n’existe plus.',forbidden:'La mémoire est réservée au MJ de la campagne.',
    kinds:{fact:'Faits',npc:'PNJ et attitude',promise:'Promesses',lead:'Pistes',place_visited:'Lieux visités',place_missed:'Lieux ratés',summary:'Résumés'},
    attitudes:{hostile:'Hostile',indifferent:'Indifférent',friendly:'Amical'}},
  en:{title:'Campaign memory',private:'GM only',all:'All',search:'Search',open:'Open',closed:'Closed',any:'Open and closed',corrected:'Corrected by the GM',removed:'Removed',
    add:'Add an entry',edit:'Edit',close:'Close',reopen:'Reopen',remove:'Remove',restore:'Restore',save:'Save',cancel:'Cancel',field_title:'Title',field_text:'Details',
    field_kind:'Type',field_attitude:'Attitude',none:'—',empty:'No entry for this filter.',more:'Show more',retry:'Retry',loading:'Loading…',badge:'corrected by the GM',
    origin:'Session',scene:'Scene',by_ai:'Observed by the AI GM',by_gm:'Added by the GM',gone:'removed',total:'entries',
    unavailable:'Campaign memory is temporarily unavailable. The game goes on.',
    conflict:'This entry changed in the meantime: the current version is shown. Your input is kept, check it and save again.',
    invalid:'Entry refused: check the title and the details.',missing:'This entry no longer exists.',forbidden:'Memory is reserved to the campaign GM.',
    kinds:{fact:'Facts',npc:'NPCs and attitude',promise:'Promises',lead:'Leads',place_visited:'Places visited',place_missed:'Places missed',summary:'Summaries'},
    attitudes:{hostile:'Hostile',indifferent:'Indifferent',friendly:'Friendly'}}};

export function memoryProblem(code:string,lang:'fr'|'en'){
  const t=LABELS[lang];
  return code==='memory_version_conflict'?t.conflict:code==='validation_error'?t.invalid:code==='not_found'?t.missing:code==='forbidden'?t.forbidden:t.unavailable;
}
const blank:Draft={id:null,version:0,kind:'fact',title:'',text:'',attitude:''};
const PAGE=50;

export function CampaignMemory({table}:{table:Table}){
  const {base,me,lang}=table,t=LABELS[lang];
  const [items,setItems]=useState<MemoryEntry[]>([]),[total,setTotal]=useState(0),[problem,setProblem]=useState(''),[loading,setLoading]=useState(false),[busy,setBusy]=useState(false);
  const [kind,setKind]=useState<Kind|''>(''),[status,setStatus]=useState<''|'open'|'closed'>(''),[corrected,setCorrected]=useState(false),[removed,setRemoved]=useState(false);
  const [q,setQ]=useState(''),[search,setSearch]=useState('');
  const [draft,setDraft]=useState<Draft|null>(null),[draftProblem,setDraftProblem]=useState('');
  const [limit,setLimit]=useState(PAGE),[opened,setOpened]=useState(false);
  const seq=useRef(0);
  const load=useCallback(async()=>{
    const mine=++seq.current;setLoading(true);
    const params=new URLSearchParams({limit:String(limit)});
    if(kind)params.set('kind',kind);if(status)params.set('status',status);if(corrected)params.set('corrected','true');if(removed)params.set('include_removed','true');if(search)params.set('q',search);
    try{const page=await api(`${base}/console/memory?${params}`);if(mine!==seq.current)return;setItems(Array.isArray(page?.items)?page.items:[]);setTotal(Number(page?.total)||0);setProblem('');}
    catch(err){if(mine===seq.current)setProblem((err as Error).message);}
    finally{if(mine===seq.current)setLoading(false);}
  },[base,kind,status,corrected,removed,search,limit]);
  // La mémoire n'est lue qu'à l'ouverture du volet : jamais en direct, jamais par le flux de la partie.
  useEffect(()=>{if(opened)load();},[opened,load]);
  const write=async(path:string,method:string,body:Record<string,unknown>)=>{
    if(!me)return null;setBusy(true);
    try{const value=await api(`${base}/console/memory${path}`,{method,body:JSON.stringify(body)},me.csrf_token);await load();return value;}
    finally{setBusy(false);}
  };
  const patch=async(entry:MemoryEntry,change:Record<string,unknown>)=>{
    try{await write('/'+entry.id.replace('memory/',''),'PATCH',{expected_version:entry.version,...change});setProblem('');}
    catch(err){setProblem((err as Error).message);if((err as Error).message==='memory_version_conflict')await load();}
  };
  const save=async()=>{
    if(!draft||!draft.title.trim())return;
    const fields={kind:draft.kind,title:draft.title.trim(),text:draft.text,attitude:draft.kind==='npc'&&draft.attitude?draft.attitude:null};
    try{
      if(draft.id)await write('/'+draft.id.replace('memory/',''),'PATCH',{expected_version:draft.version,...fields});
      else await write('','POST',{operation_id:crypto.randomUUID(),lang,...fields});
      setDraft(null);setDraftProblem('');
    }catch(err){
      const code=(err as Error).message;setDraftProblem(code);
      // Conflit : la liste est rechargée et la saisie du MJ reste dans le formulaire, sur la version à jour.
      if(code==='memory_version_conflict'&&draft.id){await load();const fresh=await api(`${base}/console/memory?limit=200&include_removed=true`).catch(()=>null);
        const current=fresh?.items?.find((item:MemoryEntry)=>item.id===draft.id);if(current)setDraft(d=>d&&{...d,version:current.version});}
    }
  };
  const field=(name:keyof Draft,value:string)=>setDraft(d=>d&&{...d,[name]:value});
  const edit=(e:MemoryEntry)=>{setDraftProblem('');setDraft({id:e.id,version:e.version,kind:e.kind,title:e.title,text:e.text,attitude:e.attitude||''});};
  return <details className="panel memory" aria-label={t.title} onToggle={e=>{if((e.currentTarget as HTMLDetailsElement).open)setOpened(true);}}>
    <summary className="section-title"><h2>{t.title}</h2><span>{t.private}{opened&&!problem?` · ${total} ${t.total}`:''}</span></summary>
    {problem&&<div className="alert" role="alert"><p>{memoryProblem(problem,lang)}</p>{problem!=='memory_version_conflict'&&<button className="secondary small" onClick={load}>{t.retry}</button>}</div>}
    <div className="chips" role="group" aria-label={t.title}>
      <button className={'chip'+(kind===''?' current':'')} aria-pressed={kind===''} onClick={()=>setKind('')}>{t.all}</button>
      {KINDS.map(k=><button key={k} className={'chip'+(kind===k?' current':'')} aria-pressed={kind===k} onClick={()=>setKind(k)}>{t.kinds[k]}</button>)}</div>
    <form className="controls memory-filters" role="search" onSubmit={e=>{e.preventDefault();setSearch(q.trim());}}>
      <label>{t.search}<input type="search" value={q} maxLength={200} onChange={e=>setQ(e.target.value)}/></label>
      <label>{t.open}/{t.closed}<select value={status} onChange={e=>setStatus(e.target.value as ''|'open'|'closed')}><option value="">{t.any}</option><option value="open">{t.open}</option><option value="closed">{t.closed}</option></select></label>
      <label className="check"><input type="checkbox" checked={corrected} onChange={e=>setCorrected(e.target.checked)}/>{t.corrected}</label>
      <label className="check"><input type="checkbox" checked={removed} onChange={e=>setRemoved(e.target.checked)}/>{t.removed}</label>
      <button className="secondary small">{t.search}</button></form>
    <div className="controls"><button className="small" disabled={busy||!me} onClick={()=>{setDraftProblem('');setDraft(blank);}}>＋ {t.add}</button></div>
    {draft&&<form className="host-block memory-form" aria-label={draft.id?t.edit:t.add} onSubmit={e=>{e.preventDefault();save();}}>
      {draftProblem&&<p className="alert" role="alert">{memoryProblem(draftProblem,lang)}</p>}
      <label>{t.field_kind}<select value={draft.kind} onChange={e=>field('kind',e.target.value)}>{KINDS.map(k=><option key={k} value={k}>{t.kinds[k]}</option>)}</select></label>
      {draft.kind==='npc'&&<label>{t.field_attitude}<select value={draft.attitude} onChange={e=>field('attitude',e.target.value)}><option value="">{t.none}</option>
        {(['hostile','indifferent','friendly'] as Attitude[]).map(a=><option key={a} value={a}>{t.attitudes[a]}</option>)}</select></label>}
      <label>{t.field_title}<input value={draft.title} maxLength={200} required onChange={e=>field('title',e.target.value)}/></label>
      <label>{t.field_text}<textarea value={draft.text} maxLength={4000} rows={3} onChange={e=>field('text',e.target.value)}/></label>
      <div className="controls"><button disabled={busy||!draft.title.trim()}>{t.save}</button><button type="button" className="quiet" onClick={()=>setDraft(null)}>{t.cancel}</button></div></form>}
    {loading&&!items.length&&!problem?<p className="muted small">{t.loading}</p>:items.length?<ul className="list memory-list">{items.map(entry=><li key={entry.id} className={'memory-entry'+(entry.removed?' removed':'')+(entry.status==='closed'?' closed':'')}>
      <span className="memory-text"><small>{t.kinds[entry.kind]}{entry.attitude?` · ${t.attitudes[entry.attitude]}`:''} · {entry.status==='open'?t.open:t.closed}{entry.removed?` · ${t.gone}`:''}
        {entry.session_ref?` · ${t.origin} ${entry.session_ref.split('/').at(-1)!.slice(0,8)}`:''}{entry.scene_ref?` · ${t.scene} ${entry.scene_ref.split('/').at(-1)}`:''} · {entry.source==='gm'?t.by_gm:t.by_ai}
        {entry.gm_corrected&&<span className="badge memory-corrected"> · ✎ {t.badge}</span>}</small>
        <strong>{entry.title}</strong>{entry.text&&<span>{entry.text}</span>}</span>
      <span className="row">
        <button className="quiet small" disabled={busy} onClick={()=>edit(entry)}>{t.edit}</button>
        {!entry.removed&&<button className="quiet small" disabled={busy} onClick={()=>patch(entry,{status:entry.status==='open'?'closed':'open'})}>{entry.status==='open'?t.close:t.reopen}</button>}
        <button className="quiet small" disabled={busy} onClick={()=>patch(entry,{removed:!entry.removed})}>{entry.removed?t.restore:t.remove}</button></span></li>)}</ul>
      :!problem&&<p className="muted small">{t.empty}</p>}
    {items.length<total&&<div className="controls"><button className="secondary small" disabled={loading} onClick={()=>setLimit(limit+PAGE)}>{t.more}</button></div>}
  </details>;
}
