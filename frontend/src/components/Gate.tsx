/** Sign-in, presence and table-opening steps before any game screen. */
import {useEffect,useRef,type ReactNode} from 'react';
import type {Table} from '../hooks/useTable';
import {messageFor} from '../guided/messages';
import {screenReady} from '../hooks/useSettled';
import {TvRally} from './TvRally';
import {SessionEnded} from './SessionEnd';
import {api} from '../api';

/** YVE-539 : le jeton du formulaire est relu juste avant l'envoi ; un onglet resté ouvert pendant une nouvelle connexion
 *  (télé dans le navigateur du MJ) aurait sinon envoyé un jeton périmé, refusé en `forbidden`. */
async function joinWithFreshToken(form:HTMLFormElement){
  try{const me=await api('/auth/me');const input=form.elements.namedItem('csrf_token') as HTMLInputElement|null;if(input&&typeof me?.csrf_token==='string')input.value=me.csrf_token;}
  catch{/* le serveur répond alors une page claire */}
  form.submit();
}

export function Gate({table,children}:{table:Table;children:ReactNode}){
  const {me,context,expired,loading,error,game,busy,mutate,refresh,lang}=table;
  const status=error||game.error;
  // Accès rapide (ART-1, ART-2) : le MJ et le joueur qui a sa fiche dans la campagne (`seated`, dit par la table) rejoignent
  // leur place sans clic. Une seule tentative par onglet ; si elle échoue, le bouton reste.
  const join=useRef<HTMLFormElement>(null),tried='rpg-table-join:'+(context?.session_id||'');
  useEffect(()=>{
    if(loading||!me||!context||expired||table.ended)return;
    if(context.presence_ready){sessionStorage.removeItem(tried);return;}
    if(!context.seated||!join.current||sessionStorage.getItem(tried))return;
    sessionStorage.setItem(tried,'1');
    void joinWithFreshToken(join.current);
  },[loading,me,context,expired,tried,table.ended]);
  const shown=Boolean(game.snapshot&&context?.table_ready&&context.presence_ready&&me&&!expired);
  useEffect(()=>{if(shown)screenReady();},[shown]);
  if(loading)return <main className="welcome"><h1>Votre table se prépare…</h1><p role="status">Connexion à la session</p></main>;
  // YVE-544 : partie terminée, avant tout contrôle de connexion ou de présence (la présence tombe avec la séance).
  if(table.ended)return <SessionEnded table={table}/>;
  if(!me||!context||expired)return <main className="welcome"><h1>Retrouver votre aventure</h1><p>{messageFor(status||'unauthorized',lang)}</p><a className="button" href={'/auth/login?return_to='+encodeURIComponent(location.pathname)}>Se reconnecter avec RPG Hub</a></main>;
  // Observateur (CDC Rôle observateur, OB-1) : il regarde exactement ce que montre la télé, jamais l'écran d'un joueur.
  if(context.observer&&!location.pathname.endsWith('/tv')){location.replace(location.pathname.replace(/\/screen$/,'')+'/tv'+location.search);return <main className="welcome"><h1>{context.name}</h1><p role="status">{lang==='en'?'Opening the watcher view…':'Ouverture de la vue observateur…'}</p></main>;}
  if(!context.presence_ready)return <main className="welcome"><h1>Votre place autour de la table</h1><p>Autorisez la présence de votre personnage dans cette session. Le hub vérifie votre fiche et votre appartenance.</p><form ref={join} action="/auth/presence/start" method="post" onSubmit={e=>{e.preventDefault();void joinWithFreshToken(e.currentTarget);}}><input type="hidden" name="csrf_token" value={me.csrf_token}/><input type="hidden" name="return_to" value={location.pathname}/><button>Rejoindre la session</button></form></main>;
  // TV appairée par code : point de ralliement jusqu'au démarrage décidé par l'hôte (P-3, P-4 ; CDC Écran salle, ES-3).
  if(context.tv&&(!context.table_ready||context.session_state!=='running'))return <TvRally table={table}/>;
  // L'observateur n'a pas le ralliement de la télé (lien pour rejoindre, joueurs connectés) : il attend le début, c'est tout.
  if(context.observer&&(!context.table_ready||context.session_state!=='running'))return <main className="welcome"><h1>{context.name}</h1><p role="status">{lang==='en'?'The game has not started yet. This screen will switch on its own.':'La partie n’a pas encore commencé. Cet écran s’affichera tout seul.'}</p></main>;
  if(!context.table_ready)return <main className="welcome"><h1>Le décor attend votre groupe</h1><p>{context.role==='gm'?'Préparez la table quand tout le monde est prêt.':'L’hôte prépare la table.'}</p>{context.role==='gm'&&<button disabled={busy} onClick={async()=>{if(await mutate('/prepare',{lang:'fr'}))await refresh();}}>Préparer la table</button>}</main>;
  if(!game.snapshot)return <main className="welcome"><h1>{context.name}</h1><p role="status">Synchronisation avec la table…</p></main>;
  return <>{children}</>;
}
