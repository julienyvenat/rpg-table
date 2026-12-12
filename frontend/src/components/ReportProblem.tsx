/** « Signaler un problème » (CDC Messages d'erreur guidés, lot 4, ME-8 à ME-10) : sur les écrans du joueur, du MJ et
 * de l'hôte. Phrase facultative ; la table ajoute le joueur et la partie, le hub l'heure, l'écran envoie l'identifiant
 * de sa dernière requête en échec. Seul l'admin le lit, dans la page santé ; aucune réponse automatique n'est promise. */
import {useState} from 'react';
import type {Table} from '../hooks/useTable';
import {lastFailedRequestId} from '../api';
import {GuidedMessage} from './GuidedMessage';

export function ReportProblem({table,screen}:{table:Table;screen:'player'|'gm'|'host'}){
  const [open,setOpen]=useState(false);const [text,setText]=useState('');const [state,setState]=useState<'idle'|'busy'|'sent'|'failed'>('idle');
  const en=table.lang==='en';
  const send=async()=>{
    setState('busy');const requestId=lastFailedRequestId();
    const done=await table.mutate('/reports',{screen,text:text.trim(),...(requestId?{request_id:requestId}:{})});
    if(done){setState('sent');setOpen(false);setText('');}else{table.setError('');setState('failed');}
  };
  return <span className="report-problem">
    <button type="button" className="quiet small" aria-expanded={open} onClick={()=>{setOpen(!open);setState('idle');}}>{en?'Report a problem':'Signaler un problème'}</button>
    {state==='sent'&&<GuidedMessage id="report_sent" lang={table.lang} onClose={()=>setState('idle')} className="report-sent"/>}
    {open&&<form className="report-form panel" aria-label={en?'Report a problem':'Signaler un problème'} onSubmit={e=>{e.preventDefault();void send();}}>
      <label>{en?'What happened? (optional)':'Que s’est-il passé ? (facultatif)'}<textarea value={text} maxLength={1000} rows={3} onChange={e=>setText(e.target.value)}/></label>
      {state==='failed'&&<GuidedMessage id="action_unavailable" lang={table.lang}/>}
      <div className="row"><button type="submit" disabled={state==='busy'}>{en?'Send':'Envoyer'}</button><button type="button" className="quiet" onClick={()=>setOpen(false)}>{en?'Cancel':'Annuler'}</button></div>
    </form>}
  </span>;
}
