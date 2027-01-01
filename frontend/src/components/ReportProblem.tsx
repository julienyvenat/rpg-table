/** « Signaler un problème » (CDC Messages d'erreur guidés, lot 4, ME-8 à ME-10) : sur les écrans du joueur, du MJ et
 * de l'hôte. Phrase facultative ; la table ajoute le joueur et la partie, le hub l'heure, l'écran envoie l'identifiant
 * de sa dernière requête en échec. Seul l'admin le lit, dans la page santé ; aucune réponse automatique n'est promise.
 * v1.1 (ME-17 à ME-20) : capture de l'écran prise à l'ouverture (avant le formulaire), montrée et décochable ; l'état
 * technique part toujours ; la personne lit le numéro de son signalement. Capture d'un écran de MJ : admin seul. */
import {useEffect,useState} from 'react';
import type {Table} from '../hooks/useTable';
import {lastFailedRequestId} from '../api';
import {captureScreen,technicalState} from '../bugReport';
import {GuidedMessage} from './GuidedMessage';

export function ReportProblem({table,screen,auto=false,initialCapture}:{table:Table;screen:'player'|'gm'|'host';auto?:boolean;initialCapture?:string}){
  const [open,setOpen]=useState(false);const [text,setText]=useState('');const [state,setState]=useState<'idle'|'capturing'|'busy'|'sent'|'failed'>('idle');
  const [capture,setCapture]=useState<string>();const [attach,setAttach]=useState(true);const [number,setNumber]=useState<number>();
  const en=table.lang==='en';
  const toggle=async(given?:string)=>{
    if(open){setOpen(false);setState('idle');setCapture(undefined);return;}
    setState('capturing');setAttach(true);setCapture(given===undefined?await captureScreen():given||undefined);setState('idle');setOpen(true);
  };
  // `auto` (☰ Signaler un problème) : le formulaire s'ouvre d'emblée, avec la capture de l'écran d'où l'on vient d'appuyer
  // (`initialCapture`, prise avant d'ouvrir cet écran ; pas de nouvelle capture ici, le récit est alors masqué).
  useEffect(()=>{if(auto)void toggle(initialCapture??'');},[]);  // eslint-disable-line react-hooks/exhaustive-deps
  const send=async()=>{
    setState('busy');const requestId=lastFailedRequestId();
    const done=await table.mutate('/reports',{screen,text:text.trim(),...(requestId?{request_id:requestId}:{}),...(capture&&attach?{capture}:{}),state:technicalState()}) as {number?:unknown}|null;
    if(done){setNumber(typeof done.number==='number'?done.number:undefined);setState('sent');setOpen(false);setText('');setCapture(undefined);}else{table.setError('');setState('failed');}
  };
  return <span className="report-problem">
    <button type="button" className="quiet small" aria-expanded={open} disabled={state==='capturing'} onClick={()=>void toggle()}>{en?'Report a problem':'Signaler un problème'}</button>
    {state==='sent'&&<><GuidedMessage id="report_sent" lang={table.lang} onClose={()=>setState('idle')} className="report-sent"/>{number!==undefined&&<span className="report-number" role="status">{en?`Report no. ${number}`:`Signalement n° ${number}`}</span>}</>}
    {open&&<form className="report-form panel" aria-label={en?'Report a problem':'Signaler un problème'} onSubmit={e=>{e.preventDefault();void send();}}>
      <label>{en?'What happened? (optional)':'Que s’est-il passé ? (facultatif)'}<textarea value={text} maxLength={1000} rows={3} onChange={e=>setText(e.target.value)}/></label>
      {capture&&<><label className="report-attach"><input type="checkbox" checked={attach} onChange={e=>setAttach(e.target.checked)}/>{en?'Attach a capture of my screen':'Joindre une capture de mon écran'}</label>
        {attach&&<img className="report-capture" src={capture} alt={en?'Capture to be attached':'Capture qui sera jointe'} width={160}/>}</>}
      {state==='failed'&&<GuidedMessage id="action_unavailable" lang={table.lang}/>}
      <div className="row"><button type="submit" disabled={state==='busy'}>{en?'Send':'Envoyer'}</button><button type="button" className="quiet" onClick={()=>{setOpen(false);setCapture(undefined);}}>{en?'Cancel':'Annuler'}</button></div>
    </form>}
  </span>;
}
