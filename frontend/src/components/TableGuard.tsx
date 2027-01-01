/** Garde-fous de table (lots 2 et 3) : carte X anonyme, « Corriger » pour les joueurs, « Annuler le dernier tour » pour l'hôte. */
import {useState} from 'react';
import type {Table} from '../hooks/useTable';

/** GF-8 : bouton discret, toute la partie. Personne, pas même l'hôte, ne sait qui l'a joué. */
export function XCard({table,compact=false}:{table:Table;compact?:boolean}){
  const [sent,setSent]=useState(false);
  return <div className="x-card">
    <button type="button" className="quiet small" aria-label="Carte X : écarter ce passage, sans avoir à dire pourquoi"
      title="Carte X : la scène change de direction, sans que personne sache qui l’a jouée"
      onClick={()=>{if(table.game.send('x_card.play',{})){setSent(true);window.setTimeout(()=>setSent(false),6000);}}}>{compact?'X':'✕ Carte X'}</button>
    {sent&&<span className="muted small x-sent" role="status">Carte X jouée, anonymement : la scène va changer de direction.</span>}
  </div>;
}

/** GF-12 : tout joueur signale une erreur du MJ IA en une phrase ; le MJ IA reformule son tour. */
export function Correct({table,startOpen=false}:{table:Table;startOpen?:boolean}){
  const [open,setOpen]=useState(startOpen),[text,setText]=useState(''),[sent,setSent]=useState(false);
  const ref=table.context?.character_ref;
  if(table.context?.gm_type!=='ai'||!ref)return null;
  const send=async()=>{if(!text.trim())return;if(await table.mutate('/corrections',{text:text.trim(),character_ref:ref,lang:table.lang})){setText('');setOpen(false);setSent(true);window.setTimeout(()=>setSent(false),6000);}};
  return <div className="correct">
    {!open&&<button type="button" className="quiet small" onClick={()=>setOpen(true)}>✎ Corriger</button>}
    {open&&<form className="controls" onSubmit={e=>{e.preventDefault();void send();}}>
      <label>Quelle erreur dans le dernier récit ? (une phrase)
        <input value={text} maxLength={300} autoFocus onChange={e=>setText(e.target.value)} placeholder="Ce PNJ est mort au chapitre 2."/></label>
      <button type="submit" disabled={table.busy||!text.trim()}>Envoyer la correction</button>
      <button type="button" className="quiet" onClick={()=>setOpen(false)}>Fermer</button>
    </form>}
    {sent&&<span className="muted small" role="status">Correction envoyée : le MJ IA reprend son dernier récit.</span>}
  </div>;
}

type Send=(path:string,body?:Record<string,unknown>)=>Promise<unknown>;

/** GF-14, GF-15 et GF-13 dans la console : annuler le dernier tour ; appliquer quand même une correction refusée. */
export function HostGuard({table,send,busy,undo}:{table:Table;send:Send;busy:boolean;undo:boolean}){
  const [forced,setForced]=useState<string[]>([]);
  const refused=table.game.events.filter(e=>e.type==='agent.correction.refused'&&typeof e.payload?.action_id==='string'
    &&!forced.includes(e.payload.action_id)).slice(-3);
  return <div className="controls stack host-guard" aria-label="Garde-fous de table">
    <button className="warn" disabled={busy||!undo} title={undo?'Revient à l’état exact d’avant le dernier tour du MJ IA':'Aucun tour à annuler'}
      onClick={()=>{if(window.confirm('Annuler le dernier tour du MJ IA ?\nLa partie revient à l’état d’avant ce tour : jets, points de vie, états, positions et ressources, y compris ce qui a changé depuis. Un seul tour peut être annulé.'))void send('/undo-turn');}}>↶ Annuler le dernier tour</button>
    {refused.map(e=>{const id=String(e.payload.action_id);return <p key={e.event_id} className="muted small">Correction refusée par le MJ IA : {String(e.payload.data?.reason||'')}{' '}
      <button className="quiet small" disabled={busy} onClick={async()=>{if(await send(`/corrections/${id.replace('action/','')}/force`))setForced(old=>[...old,id]);}}>Appliquer quand même</button></p>;})}
  </div>;
}
