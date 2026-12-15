/** ART-8 (CDC Accès rapide aux tables, lot 4) : chaque table garde son état dans l'onglet — vue, position, brouillons —,
 * par partie et par compte. En revenant d'une autre partie (sélecteur, lien direct), on retrouve exactement où on en
 * était. sessionStorage : rien ne part au serveur, rien ne survit à la fermeture de l'onglet, rien n'est écrit tant
 * qu'on ne change rien ; un autre compte dans l'onglet ne retrouve jamais les brouillons du précédent (effacés). */
import {useCallback,useEffect,useState} from 'react';
import type {Table} from './useTable';

const PREFIX='rpg-table-kept:';
/** Portée de la mémoire : cette partie, ce compte. */
export const keptScope=(table:Pick<Table,'session'|'me'>)=>table.session+':'+(table.me?.subject||'');
const key=(session:string)=>PREFIX+session;
function read(session:string):Record<string,unknown>{try{const value=JSON.parse(sessionStorage.getItem(key(session))||'{}');return value&&typeof value==='object'?value:{};}catch{return {};}}
function write(session:string,name:string,value:unknown){try{sessionStorage.setItem(key(session),JSON.stringify({...read(session),[name]:value}));}catch{/* stockage plein ou refusé : l'état reste en mémoire */}}

/** useState gardé pour cette partie. `valid` écarte une valeur gardée devenue impossible (onglet d'un autre mode). */
export function useKept<T>(session:string,name:string,initial:T,valid:(value:unknown)=>boolean=()=>true):[T,(value:T|((old:T)=>T))=>void]{
  const [value,setValue]=useState<T>(()=>{const kept=read(session)[name];return kept!==undefined&&valid(kept)?kept as T:initial;});
  const set=useCallback((next:T|((old:T)=>T))=>setValue(old=>{const value=typeof next==='function'?(next as (old:T)=>T)(old):next;if(value!==old)write(session,name,value);return value;}),[session,name]);
  return [value,set];
}

/** Position dans la page : gardée en quittant la table (changement de partie), rendue au retour une fois l'écran monté.
 * Au montage, la mémoire d'un autre compte (changement d'identité dans l'onglet) est effacée. */
export function useKeptScroll(session:string){
  useEffect(()=>{
    const subject=session.slice(session.indexOf(':')+1);
    try{for(const name of Object.keys(sessionStorage))if(name.startsWith(PREFIX)&&!name.endsWith(':'+subject))sessionStorage.removeItem(name);}catch{/* stockage refusé */}
    const kept=read(session).scroll;
    if(typeof kept==='number'&&kept>0)requestAnimationFrame(()=>window.scrollTo(0,kept));
    const save=()=>{if(window.scrollY>0||read(session).scroll!==undefined)write(session,'scroll',Math.round(window.scrollY));};
    window.addEventListener('pagehide',save);
    window.addEventListener('rpg-table-leave',save);
    return()=>{window.removeEventListener('pagehide',save);window.removeEventListener('rpg-table-leave',save);};
  },[session]);
}
