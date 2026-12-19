/** Écran de ralliement de la télé avant la partie (CDC Écran salle, ES-3) : QR pour rejoindre depuis son téléphone et
 * joueurs connectés. Le serveur ne donne qu'un nom de personnage et un rôle ; aucun jeton ni lien d'invitation. */
import {useEffect,useState} from 'react';
import {api} from '../api';
import type {Table} from '../hooks/useTable';

type Lobby={join_url:string;players:{name:string|null;role:'gm'|'player'}[]};
const TEXT={
  fr:{waiting:'La partie va commencer. Cet écran s’affichera tout seul.',scan:'Scannez pour rejoindre la partie depuis votre téléphone',
    connected:'Connectés',nobody:'Personne n’est encore connecté.',gm:'MJ',player:'Joueur'},
  en:{waiting:'The game is about to start. This screen will switch on its own.',scan:'Scan to join the game from your phone',
    connected:'Connected',nobody:'Nobody is connected yet.',gm:'GM',player:'Player'},
};

export function TvRally({table}:{table:Table}){
  const {base,lang,context}=table,text=TEXT[lang];
  const [lobby,setLobby]=useState<Lobby|null>(null);
  // Les présences vivent 90 s au hub : un nouvel arrivant apparaît au plus tard 3 s après sa connexion.
  useEffect(()=>{
    let active=true;
    const load=()=>api(base+'/tv-lobby').then(value=>{if(active)setLobby(value);}).catch(()=>{/* la vérification de rattachement de la télé gère les refus */});
    load();const timer=setInterval(load,3000);
    return()=>{active=false;clearInterval(timer);};
  },[base]);
  const players=lobby?.players||[];
  return <main className="welcome tv-rally">
    <h1>{context?.name}</h1>
    <p role="status">{text.waiting}</p>
    <div className="tv-rally-body">
      <figure><img className="tv-qr" src={base+'/tv-lobby/qr.svg'} alt={text.scan}/><figcaption>{text.scan}</figcaption></figure>
      <section aria-label={text.connected}>
        <h2>{text.connected} · {players.length}</h2>
        {lobby&&!players.length?<p>{text.nobody}</p>:<ul>{players.map((player,index)=><li key={index}>{player.name||(player.role==='gm'?text.gm:text.player)}</li>)}</ul>}
      </section>
    </div>
  </main>;
}
