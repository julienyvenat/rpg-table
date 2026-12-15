/** ART-13 : prépare la vue suivante probable d'une table (CDC Accès rapide aux tables, lot 3), sans rechargement ni connexion de plus.
 *  Seules des images que cet écran peut déjà afficher sont demandées : l'état reçu est celui du rôle (le serveur retire le caché, ART-17),
 *  et un pion non public n'est jamais préparé pour la TV ni un joueur, même présent dans l'état. */
import {useEffect,useRef} from 'react';
import type {Mode,Snapshot} from '../types';

const MAX_WARM=24;
/** Vues qui peuvent suivre, de la plus probable à la moins probable ; un combat déjà lancé passe devant. */
export const likelyNext=(snapshot:Pick<Snapshot,'mode'|'phase'>):Mode[]=>{
  const mode=snapshot.mode||'narration';
  if(mode!=='combat'&&snapshot.phase==='combat')return ['combat'];
  return mode==='narration'?['exploration']:mode==='exploration'?['combat','narration']:['exploration'];
};
const shows=(mode:Mode)=>mode!=='narration';
export const assetFile=(session:string,ref:string|null|undefined,tv:boolean)=>{
  const match=/^media:asset\/([0-9a-f-]{36})$/.exec(ref||'');
  // Même adresse que la carte (battlemap.js) : la TV demande toujours l'image publique, masquée par le serveur.
  return match&&/^[0-9a-f-]{36}$/.test(session)?`/api/v1/sessions/${session}/assets/${match[1]}/file${tv?'?view=tv':''}`:null;
};
/** Adresses à préparer : la carte et les portraits visibles, uniquement si la vue suivante affiche la carte et pas la vue courante. */
export function nextViewFiles(snapshot:Snapshot,session:string,{gm,tv}:{gm:boolean;tv:boolean}):string[]{
  const mode=snapshot.mode||'narration';
  if(shows(mode)||!likelyNext(snapshot).some(shows))return [];
  const refs=[snapshot.map?.asset_ref,...snapshot.tokens.filter(t=>gm&&!tv||t.visibility==='public').map(t=>t.asset_ref)];
  return [...new Set(refs.map(ref=>assetFile(session,ref,tv)).filter((url):url is string=>Boolean(url)))].slice(0,MAX_WARM);
}
/** `screen` : `gm` (tablette omnisciente), `tv` (projection publique) ; le téléphone du joueur n'affiche pas de grande carte et n'appelle rien. */
export function useNextView(snapshot:Snapshot|null,session:string,screen:'gm'|'tv'){
  const warm=useRef(new Map<string,HTMLImageElement>());
  const key=snapshot?nextViewFiles(snapshot,session,{gm:screen==='gm',tv:screen==='tv'}).join('\n'):'';
  useEffect(()=>{
    const wanted=new Set(key?key.split('\n'):[]);
    for(const url of [...warm.current.keys()])if(!wanted.has(url))warm.current.delete(url);
    for(const url of wanted){
      if(warm.current.has(url))continue;
      const image=new Image();image.decoding='async';image.src=url;
      // Un fichier absent ne bloque rien : la carte garde son visuel de remplacement le moment venu.
      image.decode().catch(()=>{});
      warm.current.set(url,image);
    }
  },[key]);
  useEffect(()=>{const images=warm.current;return()=>images.clear();},[]);
}
