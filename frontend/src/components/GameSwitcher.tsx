/** Sélecteur de parties (CDC Accès rapide aux tables, lot 4, ART-7 et ART-9) : dans le coin de la barre, les autres
 * parties en cours du compte, à ouvrir d'un geste sans repasser par le hub, avec la pastille « C'est ton tour ».
 * Changer de partie charge l'autre table à la place de celle-ci : la table quittée libère tout (connexion, carte,
 * sons) et garde son état dans l'onglet (useKept). Hub injoignable ou une seule partie : rien ne s'affiche. */
import {useEffect,useState} from 'react';
import {api} from '../api';

type Game={session_id:string;name:string|null;gm_type:'ai'|'human';role:'gm'|'player';host:boolean;url:string;your_turn:boolean};
const TEXT={
  fr:{open:'Mes parties',title:'Changer de partie',turn:(name:string)=>`C’est ton tour dans « ${name} »`,yourTurn:'C’est ton tour',here:'Vous êtes ici',untitled:'Partie sans nom',none:'Aucune autre partie en cours.'},
  en:{open:'My games',title:'Switch game',turn:(name:string)=>`It’s your turn in “${name}”`,yourTurn:'Your turn',here:'You are here',untitled:'Untitled game',none:'No other game in progress.'},
};

export function useMyGames(session:string){
  const [games,setGames]=useState<Game[]>([]);
  useEffect(()=>{
    let active=true;
    const load=()=>{if(document.visibilityState==='visible')api('/api/v1/me/games').then(value=>{if(active)setGames(Array.isArray(value?.items)?value.items:[]);}).catch(()=>{if(active)setGames([]);});};
    load();
    const timer=setInterval(load,20000);
    document.addEventListener('visibilitychange',load);
    return()=>{active=false;clearInterval(timer);document.removeEventListener('visibilitychange',load);};
  },[session]);
  return games;
}

/** YVE-552 : sur l'écran du joueur, « C'est ton tour dans une autre partie » est une carte du récit, plus un lien de la barre. */
export function TurnInOtherGame({session,lang}:{session:string;lang:'fr'|'en'}){
  const games=useMyGames(session),t=TEXT[lang]||TEXT.fr;
  const turn=games.find(g=>g.session_id!=='session/'+session&&g.your_turn);
  if(!turn)return null;
  return <a className="turn-badge card-turn" href={turn.url} onClick={()=>window.dispatchEvent(new Event('rpg-table-leave'))}>{t.turn(turn.name||t.untitled)}</a>;
}

/** `inline` (☰ Changer de partie) : la liste est toujours ouverte, et dit quand il n'y a pas d'autre partie. */
export function GameSwitcher({session,lang,inline=false}:{session:string;lang:'fr'|'en';inline?:boolean}){
  const games=useMyGames(session),t=TEXT[lang]||TEXT.fr;
  const [open,setOpen]=useState(inline);
  const here='session/'+session,others=games.filter(g=>g.session_id!==here);
  if(!others.length)return inline?<p className="muted">{t.none}</p>:null;
  const turn=others.find(g=>g.your_turn);
  const leave=()=>window.dispatchEvent(new Event('rpg-table-leave'));
  return <div className="game-switcher">
    {!inline&&<button className="quiet small" aria-expanded={open} aria-haspopup="true" onClick={()=>setOpen(!open)}>⇄ {t.open}{turn&&<span className="turn-dot" aria-hidden="true"/>}</button>}
    {!inline&&turn&&!open&&<a className="turn-badge" href={turn.url} onClick={leave}>{t.turn(turn.name||t.untitled)}</a>}
    {open&&<nav className="switcher-list" aria-label={t.title}><ul>
      {games.map(g=>g.session_id===here
        ?<li key={g.session_id} aria-current="page"><span>{g.name||t.untitled}</span><small>{t.here}</small></li>
        :<li key={g.session_id}><a href={g.url} onClick={leave}>{g.name||t.untitled}</a>{g.your_turn&&<span className="turn-pill">{t.yourTurn}</span>}</li>)}
    </ul></nav>}
  </div>;
}
