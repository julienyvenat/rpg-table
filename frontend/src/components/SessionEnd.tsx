/** YVE-544 : fin de séance. Chaque écran (joueur, MJ, télé) affiche « La partie est terminée », sans reconnexion ni
 *  autre page ; le MJ la termine depuis sa table, après confirmation. */
import {useState} from 'react';
import {api} from '../api';
import type {Table} from '../hooks/useTable';
import {ObserverChatArchive} from './ObserverChat';

const TEXT={
  fr:{title:'La partie est terminée',thanks:'Merci d’avoir joué ! Le journal de la séance reste à lire sur le hub.',journal:'Lire le journal',
    notebook:'Mon carnet (PDF)',home:'Retour à l’accueil',tv:'Merci d’avoir joué. Cet écran peut être éteint.',tvAgain:'Connecter la télé à une autre partie'},
  en:{title:'The game is over',thanks:'Thanks for playing! The session journal stays readable on the hub.',journal:'Read the journal',
    notebook:'My notebook (PDF)',home:'Back to home',tv:'Thanks for playing. This screen can be switched off.',tvAgain:'Connect this TV to another game'},
};

export function SessionEnded({table}:{table:Table}){
  const {context,me,session,lang}=table,t=TEXT[lang];
  if(context?.tv)return <main className="welcome ended"><h1>{t.title}</h1><p role="status">{t.tv}</p>
    <p><a className="button secondary" href="/tv">{t.tvAgain}</a></p></main>;
  const hub=me?.hub_origin||'';
  return <main className="welcome ended"><h1>{t.title}</h1><p role="status">{t.thanks}</p>
    <nav className="controls" aria-label={t.title}>
      <a className="button" href={`${hub}/sessions/${session}/journal`}>{t.journal}</a>
      {context?.role==='player'&&context.character_ref&&<a className="button secondary" href={`/api/v1/sessions/${session}/notebook/pdf?lang=${lang}`}>{t.notebook}</a>}
      <a className="button secondary" href={`${hub}/dashboard`}>{t.home}</a>
    </nav>
    {/* OB-9 : le chat des observateurs se relit une fois la partie terminée, donc depuis cet écran. */}
    <ObserverChatArchive table={table}/></main>;
}

const REFUSALS:Record<string,string>={
  presence_authorization_required:'Votre place à la table a expiré : rechargez la page, puis terminez la séance.',
  rate_limited:'Trop d’essais : patientez un instant avant de réessayer.',
};

/** « Terminer la séance » : la table se termine pour tous les écrans, puis la séance est close au hub (définitif). */
export function EndSession({table}:{table:Table}){
  const [asking,setAsking]=useState(false),[error,setError]=useState('');
  const end=async()=>{
    table.setBusy(true);setError('');
    try{await api(table.base+'/close',{method:'POST',body:'{}'},table.me?.csrf_token);table.end();}
    catch(err){setError(REFUSALS[(err as Error).message]||'La séance n’a pas pu être terminée. Réessayez.');}
    finally{table.setBusy(false);}
  };
  return <>
    <button className="quiet link end-session" onClick={()=>{setError('');setAsking(true);}}>Terminer la séance</button>
    {asking&&<div className="end-confirm panel" role="alertdialog" aria-modal="true" aria-labelledby="end-confirm-title">
      <h2 id="end-confirm-title">Terminer la séance ?</h2>
      <p>Tout le monde verra « La partie est terminée » : joueurs, télé et vous. La séance sera close sur le hub, c’est définitif.</p>
      {error&&<p role="alert">{error}</p>}
      <div className="controls"><button disabled={table.busy} onClick={()=>void end()}>Terminer pour tout le monde</button>
        <button className="secondary" disabled={table.busy} onClick={()=>setAsking(false)}>Annuler</button></div>
    </div>}
  </>;
}
