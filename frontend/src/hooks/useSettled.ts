/** ART-5 : affichage progressif (CDC Accès rapide aux tables, lot 2). La scène et la fiche passent d'abord ; les images lourdes
 *  et les sons ne sont demandés qu'une fois ce premier écran de jeu peint (`screenReady`, appelé quand le garde laisse passer
 *  l'écran). Un seul instant par page : les composants montés plus tard (changement de vue, nouvelle image) n'attendent plus.
 *  Rien n'est demandé de plus qu'avant : seul le moment change. */
import {useEffect,useState} from 'react';

let settled=false,scheduled=false;
const waiting=new Set<()=>void>();
const settle=()=>{settled=true;for(const wake of waiting)wake();waiting.clear();};
/** Le premier écran de jeu est à l'écran : deux images d'animation plus tard, il est peint. Un onglet caché n'a pas de rAF : il ne retient rien. */
export function screenReady(){
  if(settled||scheduled)return;
  scheduled=true;
  if(document.visibilityState!=='visible'||typeof requestAnimationFrame!=='function'){settle();return;}
  requestAnimationFrame(()=>requestAnimationFrame(()=>setTimeout(settle,0)));
}

export function useSettled():boolean{
  const [value,setValue]=useState(settled);
  useEffect(()=>{if(settled){setValue(true);return;}const wake=()=>setValue(true);waiting.add(wake);return()=>{waiting.delete(wake);};},[]);
  return value;
}
